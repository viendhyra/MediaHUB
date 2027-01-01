"""Через API карточки: один ответ, зеркала, резерв, недоступные и отключённые сайты."""
import asyncio,hashlib,os,sys,tempfile,time
from pathlib import Path
from unittest.mock import AsyncMock
import httpx

async def main():
    """Подменять сетевой ввод, но не фильтрацию, сортировку и реальные токены."""
    with tempfile.TemporaryDirectory() as td:
        os.environ.update(MEDIAHUB_CACHE_DB=td+'/test.db',MEDIA_ROOT=td)
        sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
        import app as a
        token='offline-test'
        with a.cache_db() as db:
            uid=db.execute("select id from accounts where login='admin'").fetchone()[0]
            db.execute("insert into account_sessions values(?,?,?)",(hashlib.sha256(token.encode()).hexdigest(),uid,time.time()+900))
            db.commit()
        a.set_setting('off35','kinozal.tv')
        a.PROWLARR_KEY='fixture'
        a.providers=AsyncMock(return_value=[dict(id=11,enable=True,protocol='torrent')])
        a.smart_search_plan=AsyncMock(return_value=dict(terms=['Пример'],corrected=''))
        a.prowlarr_search=AsyncMock(return_value=[dict(title='Пример 2023 русский дубляж 1080p',indexer='Тест',indexerId=11,
            guid='internal-id',infoHash='A'*40,seeders=50,size=12345,protocol='torrent')])
        a.torrent_upload=AsyncMock()
        seen=[]
        async def fake(url,*args):
            """Страница содержит ту же раздачу и дополнительный вариант."""
            seen.append(url)
            if 'duckduckgo.com/' in url:
                html='<a class="result__a" href="https://mirror.example/item">film</a><a class="result__a" href="https://kinozal.tv/disabled">x</a>'
            elif url=='https://mirror.example/item':
                html='<title>Пример 2023</title>'+''.join(f'<a href="magnet:?xt=urn:btih:{h*40}&dn=Пример+{year}+{q}">Пример {year} {q}</a>' for h,year,q in [('a',2023,'1080p'),('b',2023,'720p'),('c',2010,'480p')])
            elif 'rutor.info' in url:
                html=f'<table><tr><td><a href="/torrent/1"></a><a href="/torrent/1">Пример 2023 1080p</a><a href="magnet:?xt=urn:btih:{"a"*40}">link</a></td></tr></table>'
            elif 'rutracker.org' in url:raise asyncio.TimeoutError()
            elif 'bing.com/' in url:html='<rss/>'
            elif 'nnmclub.to' in url:html='<html><body></body></html>'
            else:raise OSError()
            return httpx.Response(200,content=html.encode(),headers={'content-type':'text/html; charset=utf-8'},request=httpx.Request('GET',url))
        a.web_get34=fake
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=a.app),base_url='http://testserver',cookies={'mh_session':token}) as c:
            params=dict(q='Пример',year='2023',kind='movies',original_title='Example')
            url='/api/assistant/releases'
            r=await c.get(url,params=params)
            assert r.status_code==200,r.text
            data=r.json();items=data['items'];sources={x['name']:x for x in data['sources']}
            assert len(items)==2,data
            assert set(items[0]['sources'])=={'Тест','RuTor','mirror.example'},items
            assert sources['RuTracker']['status']=='timeout' and sources['Internet Archive']['status']=='error'
            assert sources['NNM-Club']['status']=='empty' and sources['mirror.example']['count']==2
            assert not any('kinozal.tv' in u for u in seen)
            assert not any(x in r.text for x in ('magnet:','internal-id','A'*40))
            assert a.load_release(items[0]['token'])['payload']['guid']=='internal-id'
            seen.clear()
            solo=(await c.get(url,params=dict(params,provider=11))).json()
            assert not seen and solo['items'][0]['sources']==['Тест'],solo
            a.provider_search_live=AsyncMock(side_effect=asyncio.TimeoutError())
            partial=(await c.get(url,params=params)).json()
            assert len(partial['items'])==2 and any(x['name']=='Индексаторы' and x['status']=='timeout' for x in partial['sources']),partial
            a.torrent_upload.assert_not_called()
            print('OK: HTTP fallback, 3 mirrors, disabled source, partial failure, manual provider, no grab')
if __name__=='__main__':asyncio.run(main())
