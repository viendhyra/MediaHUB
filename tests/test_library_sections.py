import ast
import asyncio
import sqlite3
import tempfile
import time
import unittest
from contextlib import contextmanager
from pathlib import Path
from unittest.mock import AsyncMock, Mock
from fastapi import FastAPI, Form, HTTPException
from fastapi.testclient import TestClient


class LibrarySectionsTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.project = self.root / 'movies' / 'Карлик Нос (2003)'
        self.project.mkdir(parents=True)
        with self.db() as con:
            con.execute('create table project_sections(path text primary key,section text,media_kind text,updated_at real)')
            con.execute('create table history(path text,position real)')
            con.execute('insert into history values(?,120)', (str(self.project),))
            con.commit()
        self.row = dict(path=str(self.project), kind='movies', title='Project', position=120)
        self.scope = dict(app=FastAPI(), Form=Form, HTTPException=HTTPException, Path=Path,
                          asyncio=asyncio, time=time, cache_db=self.db, MEDIA_ROOT=self.root,
                          find_library_row=lambda kind, path: self.row if kind == 'movies' and path == str(self.project) else None,
                          family_require_edit=Mock(), log_activity=Mock(),
                          _library_cached_source=AsyncMock(side_effect=lambda kind: [dict(self.row)] if kind == 'movies' else []))
        tree = ast.parse((Path(__file__).parents[1] / 'app.py').read_text(encoding='utf-8'))
        names = {'project_section_index', 'library_cached_all', 'library_section', 'section_family_view', 'safe_media_path'}
        nodes = [n for n in tree.body if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) and n.name in names
                 or isinstance(n, ast.Assign) and any(isinstance(t, ast.Name) and t.id == 'LIBRARY_SECTIONS' for t in n.targets)]
        exec(compile(ast.Module(body=nodes, type_ignores=[]), 'app.py', 'exec'), self.scope)

    @contextmanager
    def db(self):
        con = sqlite3.connect(self.root / 'test.db')
        con.row_factory = sqlite3.Row
        try:
            yield con
        finally:
            con.close()

    def tearDown(self):
        self.temp.cleanup()

    def move(self, section):
        return asyncio.run(self.scope['library_section'](str(self.project), section))

    def items(self, section):
        return asyncio.run(self.scope['library_cached_all'](section))

    def testMovePreservesMediaTypePathAndHistoryAcrossReads(self):
        self.move('cartoons')
        self.assertEqual([], self.items('movies'))
        item = self.items('cartoons')[0]
        self.assertEqual(('movies', str(self.project), 120), (item['kind'], item['path'], item['position']))
        self.assertEqual('cartoons', item['librarySection'])
        with self.db() as con:
            self.assertEqual(120, con.execute('select position from history').fetchone()[0])
        self.scope['family_require_edit'].assert_called_once_with('movies', path=str(self.project))

    def testCrossSectionAndReturnToOriginal(self):
        self.move('anime')
        self.assertEqual('movies', self.items('anime')[0]['kind'])
        self.move('tv')
        self.assertEqual([], self.items('anime'))
        self.assertEqual(1, len(self.items('tv')))
        self.move('movies')
        self.assertEqual(1, len(self.items('movies')))
        self.assertEqual({}, self.scope['project_section_index']())

    def testPermissionDeniedDoesNotWrite(self):
        self.scope['family_require_edit'].side_effect = HTTPException(403, 'Forbidden')
        with self.assertRaises(HTTPException) as error:
            self.move('cartoons')
        self.assertEqual(403, error.exception.status_code)
        self.assertEqual({}, self.scope['project_section_index']())

    def testInvalidSectionAndOutsidePathRejected(self):
        with self.assertRaises(HTTPException):
            self.move('unknown')
        with self.assertRaises(HTTPException):
            asyncio.run(self.scope['library_section'](str(self.root.parent), 'cartoons'))
        with self.assertRaises(HTTPException):
            self.items('unknown')
        self.assertEqual({}, self.scope['project_section_index']())

    def testMissingProjectRejected(self):
        self.project.rmdir()
        with self.assertRaises(HTTPException) as error:
            self.move('cartoons')
        self.assertEqual(404, error.exception.status_code)

    def testFamilyViewDoesNotMigrateEmptyOtherSections(self):
        view = Mock(side_effect=lambda kind, group, scope, owner: group)
        self.scope['family_view'] = view
        self.assertEqual([], self.scope['section_family_view']([]))
        view.assert_not_called()
        self.assertEqual([self.row], self.scope['section_family_view']([self.row], 'family', 'mari'))
        view.assert_called_once_with('movies', [self.row], 'family', 'mari')

    def testBrowserFormAcceptsExistingUnicodeProjectPath(self):
        with TestClient(self.scope['app']) as client:
            response = client.post('/api/library/section', data={'path': str(self.project), 'section': 'cartoons'})
            self.assertEqual(200, response.status_code, response.text)
            self.assertEqual('cartoons', response.json()['section'])
            self.assertEqual('movies', self.items('cartoons')[0]['kind'])
            response = client.post('/api/library/section', data={'path': str(self.project), 'section': 'movies'})
            self.assertEqual(200, response.status_code, response.text)
        self.assertEqual({}, self.scope['project_section_index']())

    def testSingleVideoFileProjectCanMoveWithoutChangingFile(self):
        self.project.rmdir()
        self.project = self.project.with_suffix('.mkv')
        self.project.write_bytes(b'video fixture')
        self.row['path'] = str(self.project)
        with TestClient(self.scope['app']) as client:
            response = client.post('/api/library/section', data={'path': str(self.project), 'section': 'cartoons'})
            self.assertEqual(200, response.status_code, response.text)
        self.assertEqual(b'video fixture', self.project.read_bytes())
        self.assertEqual(str(self.project), self.items('cartoons')[0]['path'])
