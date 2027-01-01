import ast,sqlite3,unittest
from pathlib import Path
from unittest.mock import Mock
class Grants(unittest.TestCase):
    def test_separation_and_unlock(self):
        con=sqlite3.connect(':memory:');con.row_factory=sqlite3.Row
        con.executescript("""create table workspace_shares(id,owner_id,recipient_id,area,path,mode,created_at);
          create table accounts(id,login);insert into accounts values(1,'one'),(2,'two');
          insert into workspace_shares values(1,1,2,'files','mine','view',1),(2,2,1,'files','other','edit',2);""")
        node=next(n for n in ast.parse((Path(__file__).parents[1]/'app.py').read_text()).body if getattr(n,'name','')=='workspace_granted')
        node.decorator_list=[]
        scope=dict(Request=object,JSONResponse=lambda x,headers:x,workspace_require=Mock(return_value=1),cache_db=lambda:con)
        exec(compile(ast.Module(body=[node],type_ignores=[]),'grant','exec'),scope)
        rows=scope['workspace_granted'](None)['items']
        self.assertEqual([(i['login'],i['path']) for i in rows],[('two','mine')])
        scope['workspace_require'].side_effect=PermissionError
        with self.assertRaises(PermissionError):scope['workspace_granted'](None)
        con.close()
