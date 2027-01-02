"""Безопасность удаления на искусственных данных в отдельном временном каталоге."""
import sys,tempfile,sqlite3,tarfile,os
from pathlib import Path
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from scripts import backup_cleanup as bc
from system_setup import ensure_qbit_local_auth

def make(n,legacy=False):
    """Подготовить старую или новую копию."""
    p=root/f'20270101T1200{n:02d}Z-1234abcd'
    p.mkdir(mode=0o700)
    (p/'database-path.txt').write_text('/var/lib/mediahub/test.db')
    (p/'mediahub.env').write_text('test=true')
    db=sqlite3.connect(p/'mediahub.db')
    db.execute('create table accounts(id integer primary key)')
    db.commit();db.close()
    app=p/'app' if legacy else base/('src'+str(n))
    for f in bc.REQUIRED|{'venv/bin/activate','venv/pyvenv.cfg'}:
        (app/f).parent.mkdir(exist_ok=True,parents=True)
        (app/f).write_text('data')
    (app/'venv/bin/python').write_text('test')
    for pkg in ('fastapi','uvicorn','httpx','jinja2'):
        d=app/'venv/lib/python3.13/site-packages'/pkg
        d.mkdir(parents=True)
        (d/'__init__.py').write_text('test')
    with tarfile.open(p/('code.tar.gz' if legacy else 'app.tar.gz'),'w:gz') as tar:
        tar.add(app,arcname='.')
    if not legacy:(p/'backup.complete').touch()
    return p

with tempfile.TemporaryDirectory() as td:
    base=Path(td);root=base/'copies';root.mkdir()
    older=make(1,True);second=make(2);first=make(3,True)
    broken=make(4);(broken/'app.tar.gz').write_text('broken')
    incomplete=make(5);(incomplete/'backup.complete').unlink()
    protected=make(6);(protected/'KEEP').touch()
    symlink=root/'20270101T120007Z-1234abcd';symlink.symlink_to(first)
    bad=make(8);(bad/'mediahub.db').write_text('broken')
    other=make(9,True);(other/'app/private.txt').write_text('keep')
    mounted=make(10,True)
    partial=make(12,True);(partial/"app/venv/lib/python3.13/site-packages/uvicorn/__init__.py").unlink()
    with patch.object(bc,'mounts',return_value={mounted/'app/mount'}):
        assert bc.cleanup(root)==[older.name] and older.exists()
        assert bc.cleanup(root,True)==[older.name] and not older.exists()
        assert bc.cleanup(root,True)==[]
        assert all(d.exists() for d in [second,first,broken,incomplete,protected,symlink,bad,other,mounted,partial])
        latest=make(11)
        assert bc.cleanup(root,True)==[second.name] and first.exists() and latest.exists()
for value in ['true','false']:
    text='[Preferences]\nWebUI\\LocalHostAuth='+value+'\n'
    assert ensure_qbit_local_auth(text)==text
text=ensure_qbit_local_auth('[Preferences]\n[Other]\n')
assert text=='[Preferences]\nWebUI\\LocalHostAuth=false\n[Other]\n' and ensure_qbit_local_auth(text)==text
print('OK backup rotation, invalid archives, legacy, mounts, links, KEEP, qBittorrent')
