"""Два личных профиля и обновление сезона через HTTP + организатор. Нужен FFmpeg."""
import asyncio,errno,hashlib,json,os,subprocess,sys,tempfile,time
from pathlib import Path
from unittest.mock import patch
import httpx


async def main():
    """Проверить запреты, откат, перенос прогресса и личную полку на временной библиотеке."""
    with tempfile.TemporaryDirectory() as td:
        root=Path(td).resolve()
        folder=root/'anime'/'Example'
        folder.mkdir(parents=True)
        path=str(folder)
        src=root/'inbox/anime/Example.S01'
        src.mkdir(parents=True)
        old=folder/'S01E01.mkv'
        first=src/'Example.S01E01.mkv'
        second=src/'Example.S01E02.mkv'
        for f,color in [(old,'red'),(first,'blue'),(second,'green')]:
            subprocess.run(['ffmpeg','-loglevel','error','-f','lavfi','-i','color='+color+':size=32x32:rate=1:duration=20',
                            '-c:v','mpeg4',str(f)],check=True)
        original=old.read_bytes();replacement=first.read_bytes()
        os.environ.update(MEDIAHUB_CACHE_DB=str(root/'test.db'),MEDIA_ROOT=str(root),ANIME_ROOT=str(folder.parent),
                          TV_ROOT=str(root/'tv'),MOVIES_ROOT=str(root/'movies'),INBOX_ROOT=str(root/'inbox'))
        sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
        import app as a
        import download_organizer as org
        a.TMDB_KEY=''
        a.schedule_home_release_prefetch=lambda *args:None
        h='a'*40
        with a.cache_db() as db:
            admin=db.execute("select id from accounts where login='admin'").fetchone()[0]
            other=db.execute("insert into accounts(login,password_hash) values('second','unused')").lastrowid
            db.execute("insert into library_cache(kind,item_key,title,path,has_file,extra_json) values('anime','k','Example',?,1,?)",(path,'{"episodesTotal":3}'))
            db.execute("insert into title_owners values(?,?,?)",(path,admin,time.time()))
            db.execute("insert into account_watched values(?,?,?)",(other,path,time.time()))
            for uid,pos,done in ((admin,6,0),(other,20,1)):
                db.execute("insert into account_sessions values(?,?,?)",(hashlib.sha256(str(uid).encode()).hexdigest(),uid,time.time()+900))
                db.execute("insert into account_playback_history values(?,?,?,?,?,?,?,?)",(uid,str(old),path,pos,20,done,a.player_signature(old),time.time()))
            db.execute("insert into download_jobs(hash,kind,media_title,season,status) values(?,'anime','Example',1,'downloading')",(h,))
            db.execute("insert into download_owners values(?,?,?)",(h,admin,time.time()))
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=a.app),base_url='http://testserver',
                                     headers={'X-MediaHub-Auth':'1'},cookies={'mh_session':str(admin)}) as c:
            r=await c.post('/api/episodes',data=dict(path=path))
            assert r.status_code==200 and not r.json()['replace'],r.text
            with org.db() as db:
                assert not org._subscription36(db,folder,'anime',1,h)['manifest']
                try:
                    with org.episode_batch36(db,folder,'anime',1,h,src,None) as changed:
                        assert changed and old.read_bytes()==original and (folder/'Season 01'/second.name).exists()
                        assert not db.execute("select 1 from account_watched where user_id=?",(other,)).fetchone()
                        raise RuntimeError('отменить пробный импорт')
                except RuntimeError as err:assert str(err)=='отменить пробный импорт'
                assert db.execute("select 1 from account_watched where user_id=?",(other,)).fetchone()
            c.cookies.set('mh_session',str(other))
            assert (await c.post('/api/episodes',data=dict(path=path,replace=1))).status_code==403
            c.cookies.set('mh_session',str(admin))
            r=await c.post('/api/episodes',data=dict(path=path,replace=1))
            assert r.status_code==200 and r.json()['replace'] and r.json()['missing']==[2,3],r.text
            for ambiguous in ('S01E01+02.mkv','S01E01 and S01E02.mkv','S02E02.mkv'):
                assert not org.episode_number32(dict(name=ambiguous,season=1))
            with org.db() as db:
                db.execute("update download_owners set user_id=?",(other,))
                assert not org._subscription36(db,folder,'anime',1,h)
                db.execute("update download_owners set user_id=?",(admin,))
                db.commit()
                before=old.stat()
                os.utime(old,ns=(before.st_atime_ns,before.st_mtime_ns+1000000))
                try:
                    with org.episode_batch36(db,folder,'anime',1,h,src,None):
                        raise AssertionError('Подмена не распознана')
                except ValueError as exc:assert 'изменился' in str(exc)
                os.utime(old,ns=(before.st_atime_ns,before.st_mtime_ns))
                try:
                    with org.episode_batch36(db,folder,'anime',1,h,src,None) as changed:
                        assert changed and old.read_bytes()==replacement
                        raise RuntimeError('ошибка БД после замены')
                except RuntimeError as err:assert str(err)=='ошибка БД после замены'
                assert old.read_bytes()==original and first.exists() and second.exists()
                assert not list(folder.rglob('*.old')) and not list(folder.rglob('*.new'))
            tasks=[dict(category='anime',hash=h,progress=1,state='stoppedUP',amount_left=0,
                        name=src.name,content_path=str(src))]
            def handle(request):
                """Локальный qBittorrent снимает задачу, оставляя файлы."""
                if request.url.path.endswith('/info'):return httpx.Response(200,json=tasks)
                if request.url.path.endswith('/delete'):
                    assert b'deleteFiles=false' in request.content
                    tasks.clear()
                return httpx.Response(200)
            real_link=os.link
            crossings=[]
            def cross_volume(source,target):
                """Эмулировать EXDEV при переходе из входящих на другую ветку."""
                if Path(source).parent==src:
                    crossings.append(source)
                    raise OSError(errno.EXDEV,'cross-device link')
                return real_link(source,target)
            with patch.object(org,'login',lambda:httpx.Client(transport=httpx.MockTransport(handle))),patch.object(org.os,'system'),patch.object(org.httpx,'post'),patch.object(org.os,'link',side_effect=cross_volume):
                org.main()
            assert len(crossings)==2
            assert old.read_bytes()==replacement and not src.exists()
            with org.db() as db:
                assert json.loads(org._subscription36(db,folder,'anime',1,h)['manifest'])==org.episode_manifest36(folder,1)
                assert not db.execute("select 1 from account_watched where user_id=?",(other,)).fetchone()
            for uid,pos,done in ((admin,6,False),(other,20,True)):
                c.cookies.set('mh_session',str(uid))
                project=(await c.get('/api/player/project',params=dict(path=path))).json()
                assert project['count']==2,project
                video=next(x for x in project['items'] if x['path']==str(old))
                assert video['position']==pos and video['completed']==done,video
                changes=[x for x in (await c.get('/api/home')).json()['sections'] if x['id']=='episode-updates']
                if uid==other:assert not changes
                else:
                    card=changes[0]['items'][0]
                    assert card['added']==[2] and card['missing']==[3] and card['updateLabel']=='Сезон 1 · новая серия 2',card
            c.cookies.set('mh_session',str(admin))
            mark=await c.post('/api/player/watched',data=dict(path=str(folder/'Season 01'/second.name),watched=1))
            assert mark.status_code==200,mark.text
            assert not any(x['id']=='episode-updates' for x in (await c.get('/api/home')).json()['sections'])
            assert (await c.get('/api/episodes')).json()['items'][0]['added']==[2]
            # Новая версия второй, третья появилась извне уже после подтверждения.
            src.mkdir()
            second.write_bytes(original)
            third=src/'Example.S01E03.mkv'
            third.write_bytes(replacement)
            external=folder/'S01E03.mkv'
            external.write_bytes(original)
            with org.db() as db:
                try:
                    with patch.object(org.os,'replace',side_effect=OSError(errno.EXDEV,'cross-device rename')):
                        with org.episode_batch36(db,folder,'anime',1,h,src,None):
                            raise AssertionError('Не должно быть неатомарной замены')
                except OSError as exc:assert exc.errno==errno.EXDEV
                assert second.exists() and not list(folder.rglob('*.old')) and not list(folder.rglob('*.new'))
                db.execute("update download_jobs set status='downloading' where hash=?",(h,))
                db.execute("insert or replace into meta values('family_jobs_at','')")
                db.execute("insert into account_watched values(?,?,?)",(other,path,time.time()))
                db.execute("delete from family_events where path=?",(path,))
            tasks.append(dict(category='anime',hash=h,progress=1,state='stoppedUP',amount_left=0,
                              name=src.name,content_path=str(src)))
            with patch.object(org,'login',lambda:httpx.Client(transport=httpx.MockTransport(handle))),patch.object(org.os,'system'),patch.object(org.httpx,'post'):
                org.main()
            with org.db() as db:
                a.family_job_events(db)
                assert db.execute("select 1 from account_watched where user_id=?",(other,)).fetchone()
                assert not db.execute("select 1 from family_events where path=?",(path,)).fetchone()
                manifest=json.loads(org._subscription36(db,folder,'anime',1,h)['manifest'])
                assert set(manifest)=={'1','2'} and external.read_bytes()==original and third.exists()
                assert (folder/'Season 01'/second.name).read_bytes()==original
            project=(await c.get('/api/player/project',params=dict(path=path))).json()
            assert next(x for x in project['items'] if x['name']==second.name)['completed']
            await c.post('/api/episodes',data=dict(path=path,enabled=0))
            with org.db() as db:assert not org._subscription36(db,folder,'anime',1,h)
            print('Проверено: замена по согласию, запрет чужой задачи, откат, новая серия, два профиля, полка и отключение')


if __name__=='__main__':asyncio.run(main())
