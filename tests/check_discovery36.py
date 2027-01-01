"""Проверки на временной библиотеке без живых внешних сервисов."""
import asyncio,hashlib,os,sys,tempfile,time,json
from datetime import datetime,timezone,timedelta
from pathlib import Path
from unittest.mock import AsyncMock
import httpx
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))


def setup():
    """Подготовить временный сервер с прошедшей и будущей премьерой."""
    td=tempfile.mkdtemp()
    os.environ.update(MEDIAHUB_CACHE_DB=td+'/test.db',MEDIA_ROOT=td)
    import app as a
    a._NEXT36=time.monotonic()+3600
    a.TMDB_KEY='';a.PROWLARR_KEY=''
    a.provider_search_live=AsyncMock(return_value=[])
    a.direct34=AsyncMock(return_value=([],0))
    a.card_sources31=AsyncMock(return_value={'items':[],'sources':{}})
    a.family_torrents=AsyncMock(return_value=[])
    now=datetime.now(timezone.utc)
    with a.cache_db() as db:
        uid=db.execute("select id from accounts where login='admin'").fetchone()[0]
        db.execute("insert into account_sessions values(?,?,?)",(hashlib.sha256(b'offline-test').hexdigest(),uid,time.time()+900))
        for i,(k,title,alias,days) in enumerate([('movies','Тихий берег','Quiet Shore',-1),('movies','Далёкий маяк','Lighthouse',1),('movies','Тихий берег','Quiet Shore',-1),('tv','Тихая ночь','Night',-3),('anime','Рядом с тобой','Stay',-5)]):
            day=(now+timedelta(days=days)).date().isoformat()
            db.execute("insert into catalog(kind,mode,rank,title,year,external_id,overview,extra_json) values(?,'new',?,?,?,?,?,?)",(k,i,title,day[:4],i+10,'Описание фильма',json.dumps(dict(originalTitle=alias,releaseDate=day))))
        db.execute("insert into library_cache(kind,item_key,title,path,has_file) values('movies','secret','Тихий чужой проект','/hidden',1)")
        db.execute("insert into title_owners values(?,?,?)",("/hidden",uid+1,time.time()))
        db.execute("insert into account_library values(?,?,?,?)",(uid+1,"/hidden",time.time(),"own"))
        db.commit()
    return a


async def run():
    """Проверить фильтры и переходы по HTTP."""
    a=setup()
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=a.app),base_url='http://testserver',cookies={'mh_session':'offline-test'}) as c:
        async def get(url,**params):
            r=await c.get('/api/'+url,params=params)
            assert r.status_code==200,r.text
            return r.json()
        assert not (await get('assistant/suggest',q='т'))['items']
        names=lambda j:[x['title'] for x in j['items']]
        assert set(names(await get('assistant/suggest',q='тих')))=={'Тихий берег','Тихая ночь'}
        assert names(await get('assistant/suggest',q='бер'))==['Тихий берег']
        assert names(await get('assistant/suggest',q='quiet sh'))==['Тихий берег']
        assert names(await get('assistant/suggest',q='тих сериал'))==['Тихая ночь']
        assert names(await get('assistant/new',kind='movies'))==['Тихий берег']
        assert not (await get('assistant/new',kind='movies',offset=1))['items']
        assert {s['id'] for s in (await get('home'))['sections']} >= {'released-movies','released-tv','released-anime'}
        assert not a.card_sources31.await_count
        result=await get('assistant/search',q='Тихий берег',kind='all')
        assert result['catalog'][0]['title']=='Тихий берег',result
        assert not a.direct34.await_count and not a.provider_search_live.await_count
        print('OK: privacy, prefix, original names, type, dates, duplicates, paging, home and no torrent requests')
if __name__=='__main__':asyncio.run(run())
