"""Проверка поиска без платных вызовов."""
import asyncio,hashlib,os,sys,tempfile,time
from pathlib import Path
from unittest.mock import AsyncMock
import httpx

async def main():
    """Проверить фильтр из мобильного клиента и настройки GPT."""
    with tempfile.TemporaryDirectory() as td:
        os.environ.update(MEDIAHUB_CACHE_DB=td+'/test.db',MEDIA_ROOT=td)
        sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
        import app as a
        a.direct34=AsyncMock(return_value=([],0))
        token='offline-test'
        with a.cache_db() as db:
            uid=db.execute("select id from accounts where login='admin'").fetchone()[0]
            db.execute("insert into account_sessions values(?,?,?)",(hashlib.sha256(token.encode()).hexdigest(),uid,time.time()+900))
            for i,(k,title) in enumerate([('movies','Гарри Поттер и тайная комната'),('movies','Гринч'),('tv','Гарри Поттер'),('tv','Гринч')]):
                db.execute("insert into catalog(kind,mode,rank,title,year,external_id) values(?,'new',?,?,'2026',?)",(k,i,title,i+1))
            db.execute("update accounts set password_hash=? where id=?",(a.auth_password('temporary test'),uid))
            db.commit()
        a.card_sources31=AsyncMock(return_value={'items':[dict(title='Гарри Поттер',year='2026',poster='https://example.org/a.jpg',source='TVmaze',url='https://example.org/1')]})
        a.provider_search_live=AsyncMock(return_value=[])
        a.schedule_cards_release_prefetch=lambda *args,**kwargs:None
        a.family_torrents=AsyncMock(return_value=[])
        from scripts import chatgpt_plan as plan
        plan.ROOT=Path(td)/'siwc'
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=a.app),base_url='http://testserver',headers={'X-MediaHub-Auth':'1'},cookies={'mh_session':token}) as c:
            params=dict(q='Гарри Поттер сериал',kind='movies')
            assert (await c.get('/api/browse',params=params)).json()['items']==[]
            x=(await c.get('/api/assistant/search',params=params)).json()
            assert x['kind']=='tv' and [r['title'] for r in x['catalog']]==['Гарри Поттер'],x
            params['kind']='tv'
            y=(await c.get('/api/browse',params=params)).json()
            assert len(y['items'])==1 and y['items'][0]['poster'].endswith('.jpg'),y
            assert a.card_sources31.await_count==1
            a.provider_search_live.assert_not_awaited()
            params['q']='Гарри Поттер'
            params['year']='2026'
            assert (await c.get('/api/assistant/releases',params=params)).json()['kind']=='tv'
            a.provider_search_live.assert_awaited_once_with('Гарри Поттер','tv',None,catalog_hint=dict(title='Гарри Поттер',year='2026',kind='tv',originalTitle=''),search_ids=[])
            assert (await c.post('/api/assistant/web',data={'q':'movie'})).status_code==503
            print('OK',x['query'],x['kind'],y['items'][0]['title'],(await c.get('/api/version')).json())
if __name__=='__main__':asyncio.run(main())
