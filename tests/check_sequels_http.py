"""Полка продолжений через реальный API главной на временной медиатеке."""
import asyncio,hashlib,os,sys,tempfile,time
from pathlib import Path
import httpx

async def main():
    """Проверить персонализацию, исключения и недоступность ТМDB."""
    with tempfile.TemporaryDirectory() as td:
        root=Path(td)
        os.environ.update(MEDIAHUB_CACHE_DB=str(root/'test.db'),MEDIA_ROOT=td,MOVIES_ROOT=str(root/'movies'))
        sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
        import app as a
        a.TMDB_KEY=''
        a.schedule_home_release_prefetch=lambda *args:None
        token='offline-test'
        with a.cache_db() as db:
            uid=db.execute("select id from accounts where login='admin'").fetchone()[0]
            db.execute("insert into account_sessions values(?,?,?)",(hashlib.sha256(token.encode()).hexdigest(),uid,time.time()+900))
            for i,title in enumerate(['Полет','Чужая история','Город','Время','Вечер','Лето','Начало','Финал','Мир']):
                path=str(root/'movies'/title)
                db.execute("insert into library_cache(kind,item_key,title,path,year,has_file) values('movies',?,?,?,'2020',1)",(title,title,path))
                db.execute("insert into account_watched values(?,?,?)",(uid+int(i==1),path,100-i))
            for i,title in enumerate(['Полёт II','Чужая история 2','Город 3','Время 2','Вечер 2','Лето 2','Мир: часть вторая','Мир: часть вторая']):
                db.execute("insert into catalog(kind,mode,rank,title,year,external_id) values('movies','new',?,?,?,?)",(i,title,'2099' if i==4 else '2023',i+11))
            db.execute("insert into download_jobs(hash,kind,media_title,status) values('q','movies','Время 2','downloading')")
            db.execute("insert into library_cache(kind,item_key,title,path,year,has_file) values('movies','s2','Лето 2','/temp','2023',1)")
            db.commit()
        a._api_cache_write('franchise32|8',[dict(title='Начало',year='2020'),dict(title='Продолжение',year='2023',externalId=90,catalog='tmdb')])
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=a.app),base_url='http://testserver',cookies={'mh_session':token}) as c:
            r=await c.get('/api/home')
            assert r.status_code==200,r.text
            shelf=next(s for s in r.json()['sections'] if s['id']=='movies-sequels')
            assert [x['title'] for x in shelf['items']]==['Полёт II','Продолжение','Мир: часть вторая'],shelf
            assert shelf['type']=='media' and all(x['kind']=='movies' and not x['inLibrary'] and x['afterTitle'] and x['externalId'] and not x.get('path') for x in shelf['items'])
            with a.cache_db() as db:
                db.execute('delete from account_watched where user_id=?',(uid,))
                db.commit()
            assert all(s['id']!='movies-sequels' for s in (await c.get('/api/home')).json()['sections'])
            print('Проверено: полка продолжений, фильтрация, просмотр другого аккаунта, без сети.')

if __name__=='__main__':asyncio.run(main())
