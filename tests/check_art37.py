"""Живой API, FFmpeg и временное видео. Подмена только внешнего каталога."""
import asyncio,tempfile,os,sys,hashlib,time,subprocess
from pathlib import Path
from unittest.mock import AsyncMock
from datetime import datetime,timezone
import httpx
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))

async def main():
    """Проверить кадры, раздельные изображения, ручное подтверждение и кэш."""
    with tempfile.TemporaryDirectory() as td:
        root=Path(td);folder=root/'movies'/'Пример (2024)';folder.mkdir(parents=True)
        os.environ.update(MEDIAHUB_CACHE_DB=td+'/test.db',MEDIA_ROOT=td,MOVIES_ROOT=str(folder.parent))
        import app as a
        f=folder/'film.mp4'
        subprocess.run(['ffmpeg','-loglevel','error','-f','lavfi','-i','testsrc2=size=480x270:rate=5','-t','4','-c:v','mpeg4',str(f)],check=True)
        with a.cache_db() as db:
            uid=db.execute("select id from accounts where login='admin'").fetchone()[0]
            db.execute("insert into account_sessions values(?,?,?)",(hashlib.sha256(b'offline-test').hexdigest(),uid,time.time()+900))
            for i,(p,title,year) in enumerate([(folder,'Пример','2024'),(root/'movies'/'Другой','Другой','2021')]):
                p.mkdir(exist_ok=True)
                db.execute("insert into library_cache(kind,item_key,title,path,year,has_file) values('movies',?,?,?,?,1)",(str(i),title,str(p),year))
                db.execute("insert into account_library values(?,?,?,?)",(uid,str(p),time.time(),'own'))
                db.execute('insert into title_owners values(?,?,?)',(str(p),uid,time.time()))
            db.commit()
        match=dict(title='Пример',year='2024',source='TMDB',url='https://example.org/a',poster='https://example.org/p.jpg',backdrop='https://example.org/b.jpg',overview='Описание')
        a.card_sources31=AsyncMock(return_value={'items':[match]})
        async def original(url):
            from fastapi.responses import FileResponse
            sample=root/Path(url).name
            from PIL import Image
            Image.effect_noise((100,150),60).resize((500,750) if sample.name=="p.jpg" else (800,450)).save(sample)
            return FileResponse(sample)
        a.artwork=original
        assert not a.exact_art37([match,dict(match,url='https://example.org/b')],'Пример','2024','movies')
        assert not a.exact_art37([match],'Пример','2000','movies')
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=a.app),base_url='http://testserver',cookies={'mh_session':'offline-test'},headers={'X-MediaHub-Auth':'1'}) as c:
            r=await c.get('/api/assistant/art',params=dict(path=str(folder),quick=1))
            assert r.status_code==200,r.text
            assert len(r.json()['images'])==3 and a.card_sources31.await_count==0
            image=await c.get(r.json()['backdrop'])
            assert image.status_code==200 and image.content.startswith(b'\xff\xd8'),image.status_code
            data=(await c.get('/api/assistant/art',params=dict(path=str(folder)))).json()
            assert data['poster']!=data['backdrop'] and data['changed'] and data['overview']=='Описание',data
            res=await c.post('/api/assistant/task',data={'q':'Проверить карточки фильмов'})
            assert res.json()['running']
            await a._TASKS37[uid][0]
            stats=(await c.get('/api/assistant/task')).json()
            assert stats['checked']==2 and len(stats['review'])==1 and stats['review'][0]['title']=='Другой',stats
            assert a.card_sources31.await_count==2
            print('OK: 3 frames, separate poster/background, safe matching, cached audit, one ambiguous title')
if __name__=='__main__':asyncio.run(main())
