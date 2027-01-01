"""Подписка на 9 из 12 серий: реальное API, временный диск, макет Sonarr."""
import asyncio
import hashlib
import os
from pathlib import Path
import sys
import tempfile
import time
from unittest.mock import AsyncMock
import httpx


async def main():
    """Проверить фильтры, повторный обход и статус только после импорта."""
    with tempfile.TemporaryDirectory() as td:
        root=Path(td)
        folder=root/'anime'/'Сериал'
        folder.mkdir(parents=True)
        for i in range(1,10):(folder/f'S01E{i:02}.mkv').write_bytes(b'video')
        (folder/'S01E02.1080p.mkv').write_bytes(b'duplicate')
        path=str(folder)
        os.environ.update(MEDIAHUB_CACHE_DB=str(root/'test.db'),MEDIA_ROOT=td,ANIME_ROOT=str(folder.parent))
        sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
        import app as a
        token='offline-test'
        with a.cache_db() as db:
            uid=db.execute("select id from accounts where login='admin'").fetchone()[0]
            db.execute("insert into account_sessions values(?,?,?)",(hashlib.sha256(token.encode()).hexdigest(),uid,time.time()+900))
            db.execute("insert into library_cache(kind,item_key,title,path,has_file,extra_json) values('anime','k','Сериал',?,1,?)",(path,'{"episodesTotal":12}'))
            db.commit()
        a.SONARR_KEY='test'
        series=[dict(id=4,path=path)]
        episodes=[dict(seriesId=4,seasonNumber=1,episodeNumber=i,id=100+i,hasFile=False,
                       airDateUtc=('2099' if i==12 else '2020')+'-01-01T00:00:00Z') for i in range(1,13)]
        queue=dict(totalRecords=1,records=[dict(episodeId=111)])
        a.get_json=AsyncMock(side_effect=[series,episodes,queue]*4)
        a.post_json=AsyncMock()
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=a.app),base_url='http://testserver',headers={'X-MediaHub-Auth':'1'},cookies={'mh_session':token}) as c:
            r=await c.post('/api/episodes',data=dict(path=path,auto=1))
            assert r.status_code==200 and r.json()['missing']==[10,11,12] and not r.json()['added'],r.text
            await a.episode_tick32()
            await a.episode_tick32()
            assert a.post_json.await_count==1 and a.post_json.call_args.args[-1]['episodeIds']==[110],(a.post_json.call_args,(await c.get('/api/episodes')).text)
            assert not (await c.get('/api/episodes')).json()['items'][0]['added']
            (folder/'S01E10.mkv').write_bytes(b'file')
            assert (await c.get('/api/episodes')).json()['items'][0]['added']==[10]
            await c.post('/api/episodes',data=dict(path=path,enabled=0))
            assert not (await c.get('/api/episodes')).json()['items']
            print('Проверено: 9/12, исключены дубль, очередь, будущие серии; добавление и отключение')


if __name__=='__main__':asyncio.run(main())
