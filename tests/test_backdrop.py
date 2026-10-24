"""Широкий фон тайтла для приложения: файл из папки проекта, поиск в сети и кэш «фона нет»."""
import ast
import asyncio
import re
import tempfile
import unittest
from datetime import timedelta
from pathlib import Path
from unittest.mock import AsyncMock
from urllib.parse import quote
from fastapi import FastAPI, HTTPException, Query
from fastapi.responses import FileResponse
from fastapi.testclient import TestClient


class BackdropTests(unittest.TestCase):
    def setUp(self):
        """Загрузить обработчики фона из приложения; сеть и кэш подменены."""
        self.temp=tempfile.TemporaryDirectory();self.media=Path(self.temp.name)/'media';self.project=self.media/'movies'/'Дюна (2021)';self.project.mkdir(parents=True)
        self.cache={}
        async def cached_api_call(key,factory,ttl=None):
            if key in self.cache:return self.cache[key]
            try:fresh=await factory()
            except Exception:return None
            if fresh:self.cache[key]=fresh
            return fresh
        self.lookup=AsyncMock(return_value={"url":"https://image.tmdb.org/t/p/w1280/dune.jpg","source":"tmdb"})
        def safe_media_path(path):
            try:Path(path).resolve().relative_to(self.media.resolve());return True
            except Exception:return False
        scope=dict(asyncio=asyncio,re=re,Path=Path,quote=quote,timedelta=timedelta,HTTPException=HTTPException,Query=Query,FileResponse=FileResponse,
                   app=FastAPI(),safe_media_path=safe_media_path,cached_api_call=cached_api_call)
        tree=ast.parse((Path(__file__).parents[1]/'app.py').read_text(encoding='utf-8'))
        wanted={'backdrop_query_title','local_backdrop','backdrop','backdrop_file'}
        nodes=[n for n in tree.body if (isinstance(n,(ast.FunctionDef,ast.AsyncFunctionDef)) and n.name in wanted)
               or (isinstance(n,ast.Assign) and any(isinstance(t,ast.Name) and t.id.startswith('BACKDROP_') for t in n.targets))]
        exec(compile(ast.Module(body=nodes,type_ignores=[]),'app.py','exec'),scope)
        scope['backdrop_lookup']=self.lookup
        self.scope=scope;self.client=TestClient(scope['app'])

    def tearDown(self):
        """Закрыть клиент и удалить временную медиатеку."""
        self.client.close();self.temp.cleanup()

    def test_query_title_drops_year_and_tags(self):
        """Год, теги релиза и скобки не мешают поиску."""
        self.assertEqual(self.scope['backdrop_query_title']('Дюна (2021) [WEB-DL 1080p]'),'Дюна')
        self.assertEqual(self.scope['backdrop_query_title']('Interstellar.2014'),'Interstellar')

    def test_local_fanart_wins_and_is_served(self):
        """fanart.jpg в папке тайтла отдаётся без обращения к сети."""
        (self.project/'fanart.jpg').write_bytes(b'\xff\xd8\xffimage')
        data=self.client.get('/api/backdrop',params={'title':'Дюна','year':'2021','kind':'movies','path':str(self.project)}).json()
        self.assertEqual(data['source'],'local');self.lookup.assert_not_awaited()
        self.assertEqual(self.client.get(data['url']).status_code,200)

    def test_network_result_goes_through_artwork_and_cache(self):
        """Найденный фон идёт через кэш обложек хаба; повторный запрос сеть не трогает."""
        for _ in range(2):
            data=self.client.get('/api/backdrop',params={'title':'Дюна','year':'2021','kind':'movies'}).json()
            self.assertTrue(data['url'].startswith('/api/artwork?url=https%3A%2F%2Fimage.tmdb.org'))
        self.assertEqual(self.lookup.await_count,1)

    def test_network_error_is_not_cached(self):
        """Сбой сети не запоминается как «фона нет»."""
        self.lookup.side_effect=[OSError('нет сети'),{"url":"","source":"none"}]
        self.assertEqual(self.client.get('/api/backdrop',params={'title':'Без фона'}).json()['url'],'')
        self.assertEqual(self.client.get('/api/backdrop',params={'title':'Без фона'}).json()['source'],'none')
        self.assertEqual(self.lookup.await_count,2)

    def test_files_outside_media_are_refused(self):
        """Чужие файлы через /api/backdrop/file не отдаются."""
        outside=Path(self.temp.name)/'secret.jpg';outside.write_bytes(b'x')
        self.assertEqual(self.client.get('/api/backdrop/file',params={'path':str(outside)}).status_code,404)


if __name__=='__main__':
    unittest.main()
