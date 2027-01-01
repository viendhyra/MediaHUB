"""Проверки свободного места без обращения к установленной системе."""
import subprocess,tempfile,os
from pathlib import Path
src=(Path(__file__).resolve().parents[1]/'scripts/update.sh').read_text()
probe=src[src.index('space_check(){'):src.index('WORK=$(mktemp')]
archive=src[src.index('tar -czf "$BACKUP/app.tar.gz.part"'):src.index('cp /etc/mediahub.env')]
assert src.index('space_check backup')<src.index('systemctl stop mediahub-cache.timer')
with tempfile.TemporaryDirectory() as td:
    root=Path(td)
    app=root/'app';app.mkdir()
    dest=root/'dest';dest.mkdir()
    (app/'venv').mkdir()
    (app/'venv/python').write_text('test')
    (root/'env').write_text('MEDIAHUB_CACHE_DB='+str(root/'db'))
    (root/'db').write_text('example')
    check=probe.replace('/var/backups/mediahub',str(dest)).replace('/etc/mediahub.env',str(root/'env')).replace("'/opt'",repr(td))
    env=dict(os.environ,APP=str(app),BACKUP=str(dest))
    for free,files,ok in [(0,999999,False),(10**10,0,False),(10**10,999999,True)]:
        script=check.replace('v=os.statvfs(path)',f'v=type("fake",(),dict(f_bavail={free},f_frsize=1,f_files=999999,f_favail={files}))')
        r=subprocess.run(['bash','-ec','state(){ echo "$2"; }\n'+script+'space_check backup'],env=env,capture_output=True,text=True)
        assert (r.returncode==0)==ok,(r.stderr,r.stdout)
        if not ok:assert 'Недостаточно места' in r.stdout
    subprocess.run(['bash','-ec',archive],env=env,check=True)
    assert subprocess.check_output(['tar','-xOzf',dest/'app.tar.gz','./venv/python'])==b'test'
print('Storage guard and restore OK')
