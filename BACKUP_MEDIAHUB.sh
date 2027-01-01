#!/usr/bin/env bash
# Резервная копия MediaHub: база, настройки, ключи, аватарки, юниты systemd; пакеты игр — зеркалом рядом.
# Папка — MEDIAHUB_BACKUP_DIR из /etc/mediahub.env (лучше другой диск, чем медиатека), иначе /root.
# Хранятся последние MEDIAHUB_BACKUP_KEEP архивов (по умолчанию 14). Запускается таймером mediahub-backup.timer.
set -Eeuo pipefail
[[ $EUID -eq 0 ]] || { echo "Запусти от root."; exit 1; }
env_value(){ awk -F= -v k="$1" '$1==k{print substr($0,index($0,"=")+1)}' /etc/mediahub.env 2>/dev/null | tail -n1; }
TS="$(date +%Y%m%d-%H%M%S)"
DIR="${MEDIAHUB_BACKUP_DIR:-$(env_value MEDIAHUB_BACKUP_DIR)}"; DIR="${DIR:-/root}"
KEEP="${MEDIAHUB_BACKUP_KEEP:-$(env_value MEDIAHUB_BACKUP_KEEP)}"; KEEP="${KEEP:-14}"
[[ "$KEEP" =~ ^[1-9][0-9]*$ ]] || { echo "MEDIAHUB_BACKUP_KEEP должно быть числом"; exit 1; }
install -d -m 700 "$DIR"
OUT="$DIR/mediahub-backup-$TS.tar.gz"
TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT
mkdir -p "$TMP/etc-systemd"

if [[ -f /etc/mediahub.env ]]; then cp -a /etc/mediahub.env "$TMP/"; fi
if [[ -f /etc/fstab ]]; then cp -a /etc/fstab "$TMP/"; fi
DB_PATH="$(env_value MEDIAHUB_CACHE_DB)"
DB_PATH="${DB_PATH:-/var/lib/mediahub/cache.db}"
DATA_DIR="$(dirname "$DB_PATH")"
if [[ -f "$DB_PATH" ]]; then
  # Онлайн-копия SQLite: служба продолжает работать, копия согласована.
  python3 - "$DB_PATH" "$TMP/mediahub.db" <<'PYDB'
import sqlite3,sys
src,dst=sys.argv[1:]
a=sqlite3.connect(src,timeout=30);b=sqlite3.connect(dst,timeout=30)
try:a.backup(b)
finally:b.close();a.close()
PYDB
fi
if [[ -f /var/lib/mediahub/secrets.json ]]; then cp -a /var/lib/mediahub/secrets.json "$TMP/"; fi
if [[ -f /var/lib/mediahub/setup/storage.json ]]; then mkdir -p "$TMP/setup"; cp -a /var/lib/mediahub/setup/storage.json "$TMP/setup/"; fi
if [[ -f /var/lib/mediahub/setup/workspace-storage.json ]]; then mkdir -p "$TMP/setup"; cp -a /var/lib/mediahub/setup/workspace-storage.json "$TMP/setup/"; fi
if [[ -d "$DATA_DIR/library-posters" ]]; then cp -a "$DATA_DIR/library-posters" "$TMP/"; fi
if [[ -d "$DATA_DIR/avatars" ]]; then cp -a "$DATA_DIR/avatars" "$TMP/"; fi
for f in /etc/systemd/system/mediahub.service /etc/systemd/system/mediahub-*.service /etc/systemd/system/mediahub-*.timer; do
  if [[ -e "$f" ]]; then cp -a "$f" "$TMP/etc-systemd/"; fi
done

cat > "$TMP/RESTORE.txt" <<TXT
MediaHub backup created: $TS
Database source: $DB_PATH

Restore /etc/mediahub.env first. The MEDIAHUB_CACHE_DB path inside it determines
where mediahub.db belongs. Restore the database to that path (avatars/ and library-posters/ next to it), then restart:
  systemctl daemon-reload
  systemctl restart mediahub
The archive also contains fstab. Review disk UUIDs and mountpoints before restoring it.
Personal Workspace files are not included in this configuration archive; back them up to a separate destination.
Uploaded game packages are mirrored in $DIR/games-packages.

The archive contains API keys/secrets. Keep it private.
TXT

tar -C "$TMP" -czf "$OUT.part" .
chmod 600 "$OUT.part"; mv "$OUT.part" "$OUT"
# Пакеты игр большие и почти не меняются — зеркало без удаления вместо копии в каждом архиве.
if [[ -d "$DATA_DIR/games-packages" ]] && command -v rsync >/dev/null; then
  rsync -a "$DATA_DIR/games-packages/" "$DIR/games-packages/"
fi
ls -1t "$DIR"/mediahub-backup-*.tar.gz | tail -n +"$((KEEP+1))" | xargs -r rm -f --
echo "Backup created: $OUT"
echo "Database: $DB_PATH"
echo "IMPORTANT: archive contains API keys/passwords; keep it private."
