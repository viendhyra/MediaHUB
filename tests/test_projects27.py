import ast,hashlib,os,json,re,subprocess,shutil,tempfile,time,unittest
from pathlib import Path
from unittest.mock import patch
from fastapi import HTTPException
tree=ast.parse(Path(__file__).parents[1].joinpath("app.py").read_text())
exec(compile(ast.Module(body=[n for n in tree.body if getattr(n,'name','') in ('project_repo','project_run')],type_ignores=[]),'projects','exec'))

class GitProjects(unittest.TestCase):
 def setUp(self):
    t=tempfile.TemporaryDirectory();self.addCleanup(t.cleanup)
    self.root=Path(t.name).resolve();self.folder=self.root/'users/7/files/Код';self.folder.mkdir(parents=True)
    self.f=self.folder/'код.py';self.f.write_text('first\n')
 def go(self,action='status',**kw):return project_run(self.root,self.folder,7,'files','Код',action,**kw)
 def commit(self,branch='main'):
    return self.go('commit',branch=branch,expected=self.go(branch=branch)['token'],message='Версия')['commit']
 def test_history(self):
    one=self.commit();self.f.write_text('second\n')
    (self.folder/'doc').write_text('hi')
    self.assertIn('+second',self.go()['changes'][1]['diff'])
    two=self.commit()
    self.assertEqual(len(self.go('history',revision=two)['changes']),2)
    self.assertEqual(self.go()['changes'],[])
    self.f.unlink();self.assertEqual(self.go()['changes'][0]['kind'],'D')
    self.assertEqual(self.go()['history'][-1]['id'],one)
    repo=project_repo(self.root,7,'files','Код')
    subprocess.run(['git','--git-dir='+str(repo),'fsck','--strict'],check=True)
    self.assertNotEqual(repo,project_repo(self.root,8,'files','Код'))
    self.assertFalse((self.folder/'.git').exists())
 def test_branches(self):
    one=self.commit()
    self.go('branch',expected=one,new_branch='feature/test')
    self.f.write_text('new')
    self.commit('feature/test')
    self.assertEqual(self.go()['head'],one)
    self.assertEqual(self.f.read_text(),'new')
    with self.assertRaises(HTTPException):self.go(branch='../../x')
    with self.assertRaises(HTTPException):self.go('history',revision=self.go(branch='feature/test')['head'])
 def test_filter(self):
    (self.folder/'link').symlink_to('/etc/hosts')
    for n in ['.env','api.key','state.db','state.db-wal','one.pem']:(self.folder/n).write_text('test')
    (self.folder/'.git').mkdir()
    self.assertEqual(len(self.go()['skipped']),7)
    token=self.go()['token']
    self.f.write_text('changed')
    with self.assertRaises(HTTPException):self.go('commit',expected=token,message='old')
    self.commit();self.assertEqual(self.go()['count'],1)
 def test_empty(self):
    self.f.unlink();self.commit()
    self.assertTrue(self.go()['active'])
    with self.assertRaises(HTTPException):self.commit()
