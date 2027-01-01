"""Проверка прямого поиска и ручного подтверждения, без сети и без загрузок."""
import asyncio,hashlib,os,sys,tempfile,time
from pathlib import Path
from unittest.mock import AsyncMock
import httpx

async def main():
    """Проверить выдачу HTML, чужой тайтл, блокировку локальной ссылки и явный выбор."""
    with tempfile.TemporaryDirectory() as td:
        os.environ.update(MEDIAHUB_CACHE_DB=td+'/test.db',MEDIA_ROOT=td)
        sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
        import app as a
        token='offline-test'
        with a.cache_db() as db:
            uid=db.execute("select id from accounts where login='admin'").fetchone()[0]
            db.execute("insert into account_sessions values(?,?,?)",(hashlib.sha256(token.encode()).hexdigest(),uid,time.time()+900))
            db.commit()
        a.PROWLARR_KEY=''
        a.torrent_ids33=AsyncMock(return_value=[])
        a.torrent_upload=AsyncMock(return_value={'ok':True})
        h='a'*40
        async def fake(url):
            if 'duckduckgo.com/' in url:
                html='<a class="result__a" href="https://example.org/title">movie</a><a class="result__a" href="https://127.0.0.1/path">skip</a>'
            elif url=='https://example.org/title':
                html=f'<title>Тест 2023</title><a href="magnet:?xt=urn:btih:{h}&dn=Тест+2023+1080p+AniLibria&tr=https://bad.example">Тест</a><a href="magnet:?xt=urn:btih:{"b"*40}&dn=Чужое+2023">Чужое</a>'
            elif 'bing.com/' in url:html='<rss/>'
            else:raise AssertionError(url)
            return httpx.Response(200,content=html.encode(),headers={'content-type':'text/html; charset=utf-8'},request=httpx.Request('GET',url))
        a.web_get34=fake
        for u in ['http://example.org','https://127.0.0.1/','https://user:pass@example.org/','https://192.168.1.1/','https://example.org:9000/']:
            assert not a.web_url34(u)
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=a.app),base_url='http://testserver',headers={'X-MediaHub-Auth':'1'},cookies={'mh_session':token}) as c:
            r=await c.get('/api/assistant/releases',params={'q':'Тест','kind':'anime','year':'2023'})
            assert r.status_code==200,r.text
            items=r.json()['items']
            assert len(items)==1 and items[0]['indexer']=='example.org' and items[0]['audioLabel']=='AniLibria',r.text
            a.torrent_ids33.assert_not_called();a.torrent_upload.assert_not_called()
            res=await c.post('/api/provider-grab',data={'category':'anime','token':items[0]['token']})
            assert res.status_code==200,res.text
            assert a.torrent_upload.await_args.kwargs['magnet']=='magnet:?xt=urn:btih:'+h
            print('OK: web only, explicit grab, no Prowlarr')
if __name__=='__main__':asyncio.run(main())
