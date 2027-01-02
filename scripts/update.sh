#!/usr/bin/env bash
# Проверяемая замена кода с резервной копией и откатом после ошибки запуска.
set -Eeuo pipefail
[[ $EUID -eq 0 ]] || { echo 'Нужен root'; exit 1; }
APP=/opt/mediahub
STATE=/var/lib/mediahub/update.json
LOG=/var/lib/mediahub/update.log
mkdir -p /var/lib/mediahub /var/backups/mediahub /var/lib/mediahub/setup
exec 9>/run/mediahub-maintenance.lock; flock -n 9 || { echo 'Обновление уже выполняется'; exit 1; }
exec > >(tee -a "$LOG") 2>&1
state(){ python3 - "$STATE" "$1" "$2" <<'PY'
import json,sys,time,pathlib
p=pathlib.Path(sys.argv[1]);t=p.with_suffix('.tmp')
t.write_text(json.dumps(dict(status=sys.argv[2],message=sys.argv[3],updatedAt=time.time()),ensure_ascii=False));t.replace(p)
PY
}
exec 8>/var/lib/mediahub/setup/install.lock; flock -n 8 || { state error 'Дождитесь установки или подключения компонентов'; exit 1; }
COMMIT=${1:-}
if [[ -z "$COMMIT" ]]; then
  COMMIT=$(curl -fsSL --retry 3 https://api.github.com/repos/viendhyra/MediaHUB/commits/main | python3 -c 'import json,sys;print(json.load(sys.stdin)["sha"])') || { state error 'GitHub недоступен'; exit 1; }
fi
[[ "$COMMIT" =~ ^[0-9a-f]{40}$ ]] || { state error 'Некорректный коммит'; exit 1; }
# Оставляем две копии отката ещё до скачивания; старая программа пока работает.
if systemctl is-active --quiet mediahub.service; then
  python3 -I "$(dirname "$0")/backup_cleanup.py" --locked --apply || echo 'Пропускаю очистку; проверю доступное место'
fi
# Проверяем разделы по устройству: /opt и /var часто используют один и тот же SSD.
space_check(){
  local msg
  if ! msg=$(python3 - "$APP" /var/backups/mediahub "$1" 2>&1 <<'PY'
import os,pathlib,subprocess,sys
app,dest,phase=sys.argv[1:]
def size(path):
    """Фактический и логический объём: учитываем небольшие файлы и разреженную БД."""
    return max(int(subprocess.check_output(['du','-sb',path]).split()[0]),int(subprocess.check_output(['du','-sB1',path]).split()[0]))
env=dict(line.split('=',1) for line in pathlib.Path('/etc/mediahub.env').read_text().splitlines() if '=' in line and not line.startswith('#'))
db=pathlib.Path(env.get('MEDIAHUB_CACHE_DB','/var/lib/mediahub/cache.db').strip().strip('"').strip("'"))
dbsize=sum(size(str(p)) for p in (db,pathlib.Path(str(db)+'-wal')) if p.is_file())
used=size(app)
needs={}
def add(path,n,count):
    """Суммировать потребности на одном разделе."""
    item=needs.setdefault(os.stat(path).st_dev,[path,256*1024**2,256])
    item[1]+=n;item[2]+=count
add(dest,used*12//10+dbsize+32*1024**2,16)
if phase=='start':
    count=int(subprocess.check_output(['du','--inodes','-s',app]).split()[0])
    add('/opt',used*2+256*1024**2,count+4096)
    add('/tmp',128*1024**2,1024)
for path,n,count in needs.values():
    v=os.statvfs(path)
    free=v.f_bavail*v.f_frsize
    if free<n or (v.f_files and v.f_favail<count):
        sys.exit('Недостаточно места на разделе '+path+': доступно '+str(free//1048576)+' МиБ, требуется с запасом '+str((n+1048575)//1048576)+' МиБ. Свободных inode: '+str(v.f_favail)+', требуется '+str(count)+'. Хаб не остановлен.')
PY
  ); then
    echo "$msg"; state error "${msg:-Не удалось проверить место для обновления}"; exit 1
  fi
}
space_check start
WORK=$(mktemp -d /opt/.mediahub-update.XXXXXX)
BACKUP=/var/backups/mediahub/$(date -u +%Y%m%dT%H%M%SZ)-${COMMIT:0:8}
OLD="$WORK/previous"
SWAPPED=0; STOPPED=0; QUIESCED=0
ACTIVE_UNITS=()
resume_units(){ for unit in "${ACTIVE_UNITS[@]}"; do systemctl start --no-block "$unit" || true; done; }
recover(){
  local code=$?; trap - ERR; set +e
  if ((SWAPPED)); then
    systemctl stop mediahub.service
    mv "$APP" "$WORK/failed"
    mv "$OLD" "$APP"
    python3 - "$BACKUP" <<'PY'
import pathlib,sys,sqlite3
b=pathlib.Path(sys.argv[1]);p=pathlib.Path((b/'database-path.txt').read_text())
if (b/'mediahub.db').exists():
    a=sqlite3.connect(str(b/'mediahub.db'));c=sqlite3.connect(str(p))
    try:a.backup(c)
    finally:c.close();a.close()
PY
    if [[ -f "$BACKUP/launch.conf" ]]; then cp "$BACKUP/launch.conf" /etc/systemd/system/mediahub.service.d/launch.conf; else rm -f /etc/systemd/system/mediahub.service.d/launch.conf; fi
    systemctl daemon-reload
  fi
  if ((STOPPED)); then systemctl start mediahub.service; fi
  if ((QUIESCED)); then resume_units; fi
  state error "Обновление не завершено; проверьте $LOG. Резервная копия: $BACKUP"
  echo "Ошибка; прежний код восстановлен, если замена уже началась. $BACKUP"
  exit "$code"
}
trap recover ERR
trap 'rm -rf -- "$WORK"' EXIT
state running 'Скачиваю и проверяю новую версию'
git init -q "$WORK/source"
git -C "$WORK/source" remote add origin https://github.com/viendhyra/MediaHUB.git
git -C "$WORK/source" fetch -q --depth 1 origin "$COMMIT"
git -C "$WORK/source" checkout -q --detach FETCH_HEAD
SOURCE="$WORK/source"
[[ "$(git -C "$SOURCE" rev-parse HEAD)" == "$COMMIT" ]]
for file in app.py cache_refresh.py system_setup.py download_organizer.py VERSION.txt requirements.txt templates/index.html static/app.css scripts/update.sh; do [[ -f "$SOURCE/$file" ]]; done
VERSION=$(tr -d '\r\n' < "$SOURCE/VERSION.txt")
[[ "$VERSION" =~ ^[0-9]+(\.[0-9]+){1,3}$ ]]
python3 -m compileall -q "$SOURCE/app.py" "$SOURCE/cache_refresh.py" "$SOURCE/system_setup.py" "$SOURCE/download_organizer.py"
# venv содержит абсолютные пути: строим сразу по окончательному пути staging и
# запускаем через python -m uvicorn (без перемещённых entrypoint-скриптов).
python3 -m venv "$SOURCE/venv"
"$SOURCE/venv/bin/python" -m pip install --no-cache-dir -q -r "$SOURCE/requirements.txt"
"$SOURCE/venv/bin/python" -c 'import fastapi,httpx,jinja2,multipart,uvicorn'
[[ -d "$APP" && -f /etc/mediahub.env ]] || { echo 'Сначала установите MediaHUB'; false; }
# Не теряем вручную загруженные APK и локальные static-файлы.
cp -an "$APP/static/." "$SOURCE/static/"
git -C "$SOURCE" rev-parse HEAD > "$SOURCE/COMMIT.txt"
space_check backup
mkdir -m 700 "$BACKUP"
chmod 700 "$BACKUP"
state running 'Сохраняю код, настройки и базу'
for unit in mediahub-cache.timer mediahub-local-cache.timer mediahub-organizer.timer mediahub-cache.service mediahub-local-cache.service mediahub-organizer.service; do
  if systemctl is-active --quiet "$unit"; then ACTIVE_UNITS+=("$unit"); fi
done
QUIESCED=1
systemctl stop mediahub-cache.timer mediahub-local-cache.timer mediahub-organizer.timer 2>/dev/null || true
systemctl stop mediahub-cache.service mediahub-local-cache.service mediahub-organizer.service 2>/dev/null || true
STOPPED=1
systemctl stop mediahub.service
tar -czf "$BACKUP/app.tar.gz.part" -C "$APP" .
tar -tzf "$BACKUP/app.tar.gz.part" >/dev/null
mv "$BACKUP/app.tar.gz.part" "$BACKUP/app.tar.gz"
cp /etc/mediahub.env "$BACKUP/mediahub.env"
[[ ! -f /etc/systemd/system/mediahub.service.d/launch.conf ]] || cp /etc/systemd/system/mediahub.service.d/launch.conf "$BACKUP/launch.conf"
[[ ! -f /var/lib/mediahub/secrets.json ]] || cp /var/lib/mediahub/secrets.json "$BACKUP/secrets.json"
python3 - "$BACKUP" <<'PY'
import sqlite3,pathlib,sys
env=dict(line.split('=',1) for line in pathlib.Path('/etc/mediahub.env').read_text().splitlines() if '=' in line and not line.startswith('#'))
p=pathlib.Path(env.get('MEDIAHUB_CACHE_DB','/var/lib/mediahub/cache.db'))
if p.exists():
    a=sqlite3.connect(str(p));b=sqlite3.connect(str(pathlib.Path(sys.argv[1])/'mediahub.db'))
    try:a.backup(b)
    finally:b.close();a.close()
(pathlib.Path(sys.argv[1])/'database-path.txt').write_text(str(p))
PY
touch "$BACKUP/backup.complete"
mv "$APP" "$OLD"
SWAPPED=1
mv "$SOURCE" "$APP"
# Старые установки используют console entrypoint с путём /opt/mediahub/venv.
# Обновляем unit на module launch, чтобы новый venv не зависел от пути staging.
mkdir -p /etc/systemd/system/mediahub.service.d
PORT=$(awk -F= '$1=="MEDIAHUB_PORT" {print $2}' /etc/mediahub.env | tail -n1)
PORT=${PORT:-8090}
[[ "$PORT" =~ ^[0-9]+$ && "$PORT" -ge 1 && "$PORT" -le 65535 ]]
cat > /etc/systemd/system/mediahub.service.d/launch.conf <<EOF
[Service]
ExecStart=
ExecStart=/opt/mediahub/venv/bin/python -m uvicorn app:app --host 0.0.0.0 --port $PORT
EOF
systemctl daemon-reload
systemctl start mediahub.service
# Только слушающие TCP-сокеты процесса MediaHUB, без внешнего прокси.
check_version() {
  python3 - "$1" "$PORT" "$VERSION" <<'PY'
import http.client, ipaddress, json, os, pathlib, socket, struct, sys
pid, port, expected = sys.argv[1:]
if not pid.isdecimal() or int(pid) < 1:
    sys.exit("Нет активного процесса mediahub.service")
proc = pathlib.Path("/proc") / pid
sockets = set()
for fd in (proc/"fd").iterdir():
    try:
        sockets.add(os.readlink(fd))
    except FileNotFoundError:
        pass
for table, family, local in (("tcp", socket.AF_INET, "127.0.0.1"), ("tcp6", socket.AF_INET6, "::1")):
    path = proc/"net"/table
    if not path.exists():
        continue
    for line in path.read_text().splitlines()[1:]:
        fields = line.split()
        if fields[3] != "0A" or f"socket:[{fields[9]}]" not in sockets:
            continue
        raw, number = fields[1].split(":")
        if int(number, 16) != int(port):
            continue
        packed = b"".join(struct.pack("=I", int(raw[i:i+8], 16)) for i in range(0,len(raw),8))
        address = ipaddress.ip_address(socket.inet_ntop(family, packed))
        host = local if address.is_unspecified else str(address)
        conn = http.client.HTTPConnection(host, int(port), timeout=2)
        try:
            conn.request("GET", "/api/version")
            response = conn.getresponse()
            data = json.loads(response.read(4096))
            if response.status == 200 and isinstance(data, dict) and data.get("name") == "MediaHub" and data.get("version") == expected:
                print(f"MediaHUB {expected}: проверен адрес {host}, порт {port}")
                sys.exit(0)
            print(f"Не совпала версия или ответ MediaHUB ({host}, HTTP {response.status})", file=sys.stderr)
        except (OSError, ValueError, http.client.HTTPException) as exc:
            print(f"Проверка {host}: {type(exc).__name__}", file=sys.stderr)
        finally:
            conn.close()
sys.exit(f"Нет подтверждения версии {expected} на порту {port}, PID {pid}")
PY
}
for ((i=0;i<40;i++)); do
  pid=$(systemctl show -p MainPID --value mediahub.service || true)
  if check_version "$pid" 2>"$WORK/probe.log"; then
    resume_units
    python3 -I "$APP/scripts/backup_cleanup.py" --locked --apply || echo 'Не удалось очистить копии; новая версия запущена'
    state complete "Установлена версия $VERSION. Резервная копия: $BACKUP"
    echo "MediaHUB $VERSION готов; резервная копия: $BACKUP"
    exit 0
  fi
  sleep 2
done
cat "$WORK/probe.log"
echo 'Новая версия не прошла проверку запуска'; false
