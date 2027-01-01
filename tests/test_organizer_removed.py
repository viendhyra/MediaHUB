"""Задача, чью раздачу удалили из qBittorrent, перестаёт висеть как «скачивается»."""
import ast
import sqlite3
import unittest
from datetime import datetime, timezone
from pathlib import Path


class RemovedJobsTests(unittest.TestCase):
    def test_mark_removed(self):
        tree=ast.parse((Path(__file__).resolve().parents[1]/'download_organizer.py').read_text(encoding='utf-8'))
        node=next(n for n in tree.body if isinstance(n,ast.FunctionDef) and n.name=='mark_removed_jobs')
        scope=dict(datetime=datetime,timezone=timezone);exec(compile(ast.Module(body=[node],type_ignores=[]),'organizer','exec'),scope)
        con=sqlite3.connect(':memory:');con.row_factory=sqlite3.Row
        con.execute('create table download_jobs(hash,status,created_at,error)')
        rows=[('gone','downloading','2026-11-01T10:00:00+00:00'),('alive','downloading','2026-11-01T10:00:00+00:00'),
              ('fresh','downloading','2026-12-07T19:30:00+00:00'),('done','organized','2026-11-01T10:00:00+00:00')]
        con.executemany('insert into download_jobs values(?,?,?,"")',rows)
        jobs={r['hash']:dict(r) for r in con.execute('select * from download_jobs')}
        now=datetime(2026,12,7,20,0,tzinfo=timezone.utc).timestamp()
        self.assertFalse(scope['mark_removed_jobs'](con,jobs,[],now))   # qBittorrent ещё пуст — ничего не трогаем
        self.assertTrue(scope['mark_removed_jobs'](con,jobs,[{'hash':'ALIVE'}],now))
        status={r['hash']:r['status'] for r in con.execute('select hash,status from download_jobs')}
        self.assertEqual(status,{'gone':'removed','alive':'downloading','fresh':'downloading','done':'organized'})


if __name__=='__main__':unittest.main()
