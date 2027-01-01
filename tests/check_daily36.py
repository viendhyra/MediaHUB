"""Два запуска и перезапуск процесса: один внешний обход, никаких запросов Plus."""
import asyncio,tempfile,os,sys,hashlib,time
from pathlib import Path
from unittest.mock import AsyncMock
from datetime import datetime,timezone
import httpx
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))

async def main():
    """Проверить суточный интервал, права профиля и корректность сводки."""
    with tempfile.TemporaryDirectory() as td:
        os.environ.update(MEDIAHUB_CACHE_DB=td+'/test.db',MEDIA_ROOT=td)
        import app as a
        from scripts import chatgpt_plan as plan
        plan.ROOT=Path(td)/'siwc'
        day=datetime.now(timezone.utc).date().isoformat()
        with a.cache_db() as db:
            db.execute("insert into accounts(login,password_hash) values('guest','none')")
            for login in ('admin','guest'):
                uid=db.execute('select id from accounts where login=?',(login,)).fetchone()[0]
                db.execute("insert into account_sessions values(?,?,?)",(hashlib.sha256(login.encode()).hexdigest(),uid,time.time()+900))
            db.execute("insert into library_cache(kind,item_key,title,path,year,has_file) values('tv','l','Уже есть','/old',?,1)",(day[:4],))
            db.commit()
        async def sample(k):
            if k=='anime':raise TimeoutError()
            return [dict(kind=k,title='Уже есть' if k=='tv' else 'Новый фильм',year=day[:4],releaseDate=day)]
        a.fresh_source36=AsyncMock(side_effect=sample);a.episode_tick32=AsyncMock(return_value=0)
        a.assistant_web32=AsyncMock()
        await asyncio.gather(a.collect36(),a.collect36())
        a._NEXT36=0
        await a.collect36()
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=a.app),base_url='http://testserver') as c:
            c.headers['Authorization']='Bearer guest'
            assert (await c.get('/api/assistant/status')).status_code==403
            c.headers['Authorization']='Bearer admin'
            for _ in range(3):
                x=(await c.get('/api/assistant/status')).json()
                assert x['found']==2 and x['added']==2 and x['inLibrary']==1 and x['errors'],x
                assert x['nextCheck']-x['lastCheck']==86400 and not x['linked']
                await c.get('/api/assistant/new')
            assert a.fresh_source36.await_count==3
            a.episode_tick32.assert_awaited_once()
            a.assistant_web32.assert_not_awaited()
            with a.cache_db() as db:db.execute("update meta set value='1' where key='assistant36:start'")
            await a.collect36()
            assert (await c.get('/api/assistant/status')).json()['added']==0
            print('OK: 24h persistent, one concurrent run, admin-only, catalog vs library, deduplication')
if __name__=='__main__':asyncio.run(main())
