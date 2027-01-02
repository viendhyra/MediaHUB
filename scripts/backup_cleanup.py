"""Очистка только резервных копий обновлятора. Без аргументов — просмотр."""
import argparse
import zlib
import fcntl
import os
from pathlib import Path
import re
import shutil
import sqlite3
import stat
import subprocess
import tarfile

ROOT=Path('/var/backups/mediahub')
LOCK=Path('/run/mediahub-maintenance.lock')
NAME=re.compile(r'[0-9]{8}T[0-9]{6}Z-[0-9a-f]{8}')
COMMON={'mediahub.env','database-path.txt','mediahub.db','secrets.json','launch.conf'}
REQUIRED={'app.py','VERSION.txt','templates/index.html','scripts/update.sh','requirements.txt','static/app.css'}


def mounts():
    """Включить bind-mount, даже если его устройство совпадает с родительским."""
    return {Path(re.sub(r'\\([0-7]{3})',lambda m:chr(int(m[1],8)),s.split()[4]))
            for s in Path('/proc/self/mountinfo').read_text().splitlines()}


def layout(p,protected):
    """Отбрасываем симлинки верхнего уровня, посторонние файлы и вложенные диски."""
    st=p.lstat()
    if not stat.S_ISDIR(st.st_mode) or st.st_uid!=os.geteuid() or st.st_mode&0o077:return ''
    if any(p==m or p in m.parents for m in protected):return ''
    names={f.name for f in p.iterdir()}
    if not {'mediahub.env','database-path.txt','mediahub.db'}<=names:return ''
    extra=names-COMMON
    if extra=={'app.tar.gz','backup.complete'}:kind='app.tar.gz'
    elif extra=={'app','code.tar.gz'}:kind='code.tar.gz'
    else:return ''
    for f in p.iterdir():
        info=f.lstat()
        if f.name=='app':
            if not stat.S_ISDIR(info.st_mode):return ''
        elif not stat.S_ISREG(info.st_mode) or info.st_nlink!=1:return ''
    if not (p/'mediahub.env').stat().st_size or not (p/'database-path.txt').read_text().strip().startswith('/'):return ''
    return kind


def verified(p,kind):
    """Сверить состав архива, целостность gzip, SQLite и старую распакованную копию."""
    archive=p/kind
    legacy=kind=='code.tar.gz'
    files=set();members=set()
    with tarfile.open(archive,'r|gz') as tar:
        for member in tar:
            name=member.name.removeprefix('./')
            members.add(name)
            if member.isfile() and member.size>0:files.add(name)
    if not REQUIRED<=files:return False
    if subprocess.run(['gzip','-t','--',str(archive)],stderr=subprocess.DEVNULL).returncode:return False
    if legacy:
        # Частичный cp при ENOSPC мог успеть создать activate, но не библиотеки.
        app=p/'app'
        if not (app/'venv/bin/python').is_file():return False
        if not any(all((site/pkg/'__init__.py').is_file() for pkg in ('fastapi','uvicorn','httpx','jinja2'))
                   for site in (app/'venv/lib').glob('python*/site-packages')):return False
        for f in app.rglob('*'):
            rel=f.relative_to(app)
            if rel.parts[0]=='venv' or '__pycache__' in rel.parts:continue
            if str(rel) not in members:return False
        for name in REQUIRED|{'venv/bin/activate','venv/pyvenv.cfg'}:
            f=p/'app'/name
            if f.resolve()!=f or not f.is_file() or not f.stat().st_size:return False
    elif 'venv/bin/activate' not in files:return False
    db=p/'mediahub.db'
    if db.stat().st_size<512:return False
    con=sqlite3.connect(db.as_uri()+'?mode=ro&immutable=1',uri=True)
    try:
        con.execute('pragma trusted_schema=off')
        return con.execute("select 1 from sqlite_master where type='table' and name='accounts'").fetchone()==(1,) and con.execute('pragma quick_check(1)').fetchone()==('ok',)
    finally:con.close()


def cleanup(root,apply=False):
    """Две новейшие проверенные копии оставляем; сомнительные каталоги не трогаем."""
    if not root.exists():return []
    if root.resolve()!=root or root.stat().st_uid!=os.geteuid() or root.stat().st_mode&0o022:
        raise RuntimeError('Небезопасный каталог копий')
    if not shutil.rmtree.avoids_symlink_attacks:raise RuntimeError('Нужна защита от подмены путей')
    protected=mounts()
    keep=0
    removed=[]
    for p in sorted(root.iterdir(),reverse=True):
        if not NAME.fullmatch(p.name):continue
        try:
            kind=layout(p,protected)
            if not kind or not verified(p,kind):
                print('Пропуск: неполная или нестандартная копия',p.name)
                continue
            if keep<2:
                keep+=1
                print('Сохранить:',p.name)
                continue
            if apply:
                if layout(p,mounts())!=kind:continue
                shutil.rmtree(p)
            print('Удалена:' if apply else 'К удалению:',p.name)
            removed.append(p.name)
        except (OSError,ValueError,sqlite3.Error,tarfile.TarError,EOFError,zlib.error) as err:
            print('Пропуск:',p.name,type(err).__name__)
    print('Проверенных копий оставлено:',keep,'; удалено:' if apply else '; к удалению:',len(removed))
    return removed


def main():
    """Самостоятельный запуск и сериализация с установщиком через flock."""
    cli=argparse.ArgumentParser()
    cli.add_argument('--apply',action='store_true')
    cli.add_argument('--locked',action='store_true')
    args=cli.parse_args()
    if os.geteuid()!=0:raise SystemExit('Запустите от root')
    with LOCK.open('a') as lock:
        fd=9 if args.locked else lock.fileno()
        if not os.path.samestat(os.fstat(fd),os.fstat(lock.fileno())):raise SystemExit('Нет блокировки обновления')
        try:fcntl.flock(fd,fcntl.LOCK_EX|fcntl.LOCK_NB)
        except BlockingIOError:raise SystemExit('Обновление уже выполняется')
        cleanup(ROOT,args.apply)


if __name__=='__main__':main()
