"""Проверка поиска с локальными дублями и подменой только внешних источников."""
import asyncio,hashlib,os,sys,tempfile,time,json
from pathlib import Path
from unittest.mock import AsyncMock
import httpx

async def main():
    """Проверить сортировку, фильтры, старый кэш и подключённые источники."""
    with tempfile.TemporaryDirectory() as td:
        os.environ.update(MEDIAHUB_CACHE_DB=td+'/test.db',MEDIA_ROOT=td)
        sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
        import app as a
        a.direct34=AsyncMock(return_value=([],0))
        token='offline-test'
        with a.cache_db() as db:
            uid=db.execute("select id from accounts where login='admin'").fetchone()[0]
            db.execute("insert into account_sessions values(?,?,?)",(hashlib.sha256(token.encode()).hexdigest(),uid,time.time()+900))
            db.execute("insert into bindings(kind,indexer_id,enabled) values('anime',4,0)")
            db.commit()
        for title in ['Eng Dub','RUS SUB','ENG + русские субтитры','без озвучки','без дубляжа','JPN SUB RUS','DUB']:
            assert not a.release_smart_score(title)['russian'],title
        assert a.voice33('Русский дубляж','tv')[0]==4
        assert a.voice33('AniLiberty','anime')[0]==5
        a.providers=AsyncMock(return_value=[dict(id=i,enable=i!=3,protocol='usenet' if i==5 else 'torrent') for i in range(1,6)])
        a.smart_search_plan=AsyncMock(return_value=dict(terms=['Тест'],corrected=''))
        a.catalog_search_live=AsyncMock(return_value=[])
        titles=['2160p ENG RUS SUB','1080p MVO','720p русский дубляж MVO','1080p AniLibria']
        a.prowlarr_search=AsyncMock(return_value=[dict(title='Тест '+name,indexer='mock',indexerId=1,seeders=50-i,size=2**31,guid=str(i)) for i,name in enumerate(titles)])
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=a.app),base_url='http://testserver',cookies={'mh_session':token}) as c:
            r=await c.get('/api/assistant/releases',params={'q':'Тест','kind':'anime'})
            assert r.status_code==200,r.text
            items=r.json()['items']
            print([(x['quality'],x['audioOptions']) for x in items])
            assert a.prowlarr_search.await_args.args[2]==[1,2]
            assert [x['audioLabel'] for x in items]==['AniLibria','Русский дубляж','RU · озвучка','']
            assert 'Многоголосый' in items[1]['audioOptions']
            assert not items[-1]['russianAudio']
            assert a._prefetch_items({'kind':'anime','result_json':json.dumps(items[::-1])})[0]['audioLabel']=='AniLibria'
            assert (await c.get('/api/assistant/releases',params={'q':'Тест','kind':'anime','provider':4})).status_code==400
            print('OK')
if __name__=='__main__':asyncio.run(main())
