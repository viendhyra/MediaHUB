"""Проверка каталога, карточки и локальной обложки с отключённой сетью."""
import asyncio
import hashlib
import os
from pathlib import Path
import sys
import tempfile
import time
from unittest.mock import AsyncMock, patch
import httpx


async def main():
    """Запустить реальное API портала на временной базе и папке аниме."""
    with tempfile.TemporaryDirectory() as td:
        root=Path(td)
        folder=root/'anime'/'Сериал'
        episode=folder/'Season 01'/'episode.mkv'
        episode.parent.mkdir(parents=True)
        episode.write_bytes(b'video')
        os.environ.update(MEDIAHUB_CACHE_DB=str(root/'test.db'),MEDIA_ROOT=td,ANIME_ROOT=str(folder.parent))
        sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
        import app as a
        token='offline-test'
        with a.cache_db() as db:
            uid=db.execute("select id from accounts where login='admin'").fetchone()[0]
            db.execute("insert into account_sessions values(?,?,?)",(hashlib.sha256(token.encode()).hexdigest(),uid,time.time()+900))
            db.execute("insert into library_cache(kind,item_key,title,path,has_file,catalog_source,overview) values('anime','k','Сериал',?,1,'filesystem','Локальная медиатека')",(str(folder),))
            db.execute("insert into download_jobs(hash,kind,final_path,status) values('h','anime',?,'organized')",(str(episode),))
            db.execute("insert into download_meta(hash,title,year,poster,overview) values('h','Другое название','2026','https://example.org/a.jpg','Текст')")
            db.commit()
            index=a.download_meta_index(db)
            assert not a.download_meta_for(index,str(folder),'Сериал','tv')
            assert not a.download_meta_for(index,str(folder),'Сериал','anime','2023')
            assert not a.download_meta_for(index,'/other','Другое','anime')
        a.family_torrents=AsyncMock(return_value=[])
        a.schedule_library_detail_warm=lambda *args:None
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=a.app),base_url='http://testserver',headers={'X-MediaHub-Auth':'1'},cookies={'mh_session':token}) as c:
            r=await c.get('/api/library-cached?kind=anime&scope=family')
            x=r.json()[0]
            assert x['poster']=='https://example.org/a.jpg' and x['overview']=='Текст' and x['year']=='2026',x
            with patch.object(a,'fetch_page_resource',AsyncMock(return_value=(httpx.Response(200,content=b'<meta property="og:title" content="Series"><meta property="og:image" content="/a.jpg">',request=httpx.Request('GET','https://example.org/page')),''))):
                r=await c.post('/api/library/card-search',data={'kind':'anime','url':'https://example.org/page'})
                assert r.json()['items'][0]['poster']=='https://example.org/a.jpg',r.text
            image=b'\xff\xd8\xff'+b'demo'
            with patch.object(a,'fetch_page_resource',AsyncMock(return_value=(httpx.Response(200,content=image),''))):
                r=await c.post('/api/library/manual-meta',data={'kind':'anime','path':str(folder),'item_key':'k','new_title':'Название','poster':x['poster'],'overview':'Описание','year':'2026'})
                assert r.status_code==200,r.text
                url=r.json()['item']['poster']
                assert url.startswith('/api/library/posters/')
            for entry in a.ARTWORK_ROOT.glob('*.img'):entry.unlink()
            with patch.object(a,'fetch_page_resource',AsyncMock(side_effect=AssertionError('network'))):
                assert (await c.get(url)).content==image
                result=(await c.get('/api/library-cached?kind=anime&scope=family')).json()[0]
                assert result['poster']==url and result['overview']=='Описание',result
                assert (await c.get('/api/library/posters/bad')).status_code==404
            print('Карточка, сезон, ручная привязка, обложка без сети: OK')


if __name__=='__main__':asyncio.run(main())
