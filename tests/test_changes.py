"""Отпечаток изменений: меняется от новых тайтлов и загрузок, но не от прогресса раздачи."""
import ast
import hashlib
import sqlite3
import unittest
from pathlib import Path


class ChangesTests(unittest.TestCase):
    def test_stamp(self):
        con=sqlite3.connect(':memory:')
        con.executescript('''create table library_cache(kind,item_key,title,added_at,has_file);
            create table download_jobs(hash,status,created_at,completed_at);
            create table friend_downloads(status,created_at,updated_at,done);
            create table family_events(id integer primary key);
            create table account_library(user_id,path,added_at);''')
        class Db:
            def __enter__(self):return con
            def __exit__(self,*a):return False
        app=type('App',(),{'get':lambda self,path:(lambda f:f)})()
        tree=ast.parse((Path(__file__).resolve().parents[1]/'app.py').read_text(encoding='utf-8'))
        node=next(n for n in tree.body if isinstance(n,ast.FunctionDef) and n.name=='changes')
        scope=dict(app=app,cache_db=Db,hashlib=hashlib,auth_user_id=lambda:1)
        exec(compile(ast.Module(body=[node],type_ignores=[]),'app.py','exec'),scope)
        stamp=lambda:scope['changes']()['stamp']
        first=stamp();self.assertEqual(first,stamp())
        con.execute("insert into download_jobs values('h','downloading','2026-12-07',null)");second=stamp();self.assertNotEqual(first,second)
        con.execute("insert into friend_downloads values('downloading',1,1,0)");third=stamp();self.assertNotEqual(second,third)
        con.execute('update friend_downloads set done=50,updated_at=2');self.assertEqual(third,stamp())
        con.execute("insert into library_cache values('tv','k','Новый','2026-12-07',1)");self.assertNotEqual(third,stamp())


if __name__=='__main__':unittest.main()
