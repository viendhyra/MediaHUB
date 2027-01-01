"""Приоритет родных источников, дубли, отключения и состояние веб-поиска."""
import tempfile,sys,os,asyncio,httpx
from pathlib import Path
from unittest.mock import AsyncMock

async def main():
    """Проверить реальную цепочку с контролируемыми ответами сайтов."""
    with tempfile.TemporaryDirectory() as td:
        sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
        os.environ.update(MEDIA_ROOT=td,MEDIAHUB_CACHE_DB=td+'/test.db')
        import app as a
        a.AUTH_USER.set({'is_admin':1,'id':1})
        h='f'*40;mag='magnet:?xt=urn:btih:'+h
        async def fake(url,*args):
            req=httpx.Request('GET',url)
            if 'app/search' in url:return httpx.Response(200,request=req,json=[{'id':42,'name':{'main':'Пример','english':'Example'},'alias':'example','year':2024}])
            if 'anime/releases/42' in url:return httpx.Response(200,request=req,json={'torrents':[{'label':'Example 1080p','quality':{'value':'1080p'},'magnet':mag,'size':42,'seeders':3}]})
            if 'nyaa.si' in url:return httpx.Response(200,request=req,text=f'<rss><item><title>Example 720p</title><nyaa:categoryId>1_2</nyaa:categoryId><nyaa:infoHash>{h}</nyaa:infoHash></item></rss>')
            if 'rutor.info' in url:return httpx.Response(200,request=req,text=f'<table><tr><td><a href="/torrent/1">Пример 2024 Русский дубляж 720p</a><a href="{mag.replace(h,"d"*40)}">link</a></td></tr></table>')
            raise OSError()
        a.web_get34=fake;a.web_hits34=AsyncMock(return_value=[])
        hint={'title':'Пример','kind':'anime','originalTitle':'Example','year':'2024'}
        assert len(a.sites35()['items'])==11
        rows,count=await a.direct34(hint)
        assert len(rows)==2 and count==3,(rows,count,a._SITE_STATE35)
        assert rows[0]['indexer'].startswith('AniLibria')
        a.web_hits34.assert_not_called()
        a.change_sites35('anilibria.top rutor.info')
        rows,count=await a.direct34(hint)
        assert len(rows)==1 and rows[0]['indexer']=='Nyaa'
        assert a.web_hits34.await_count==2
        a.web_hits34.reset_mock()
        a.change_sites35(' '.join(a.SITES35))
        assert not (await a.direct34(hint))[0]
        assert a.web_hits34.await_count==2
        print('OK: 11 sources, studio priority, deduplication, exclusions, fallback')
if __name__=='__main__':asyncio.run(main())
