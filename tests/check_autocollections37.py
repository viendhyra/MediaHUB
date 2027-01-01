"""Локальный сбор франшиз через API для двух профилей. Файлы не изменяются."""
import asyncio,hashlib,json,os,sys,tempfile,time
from pathlib import Path
from unittest.mock import patch
import httpx


async def main():
    """Проверить нумерацию, локальную привязку, приватность, отключение и ручную правку."""
    with tempfile.TemporaryDirectory() as td:
        root=Path(td)
        movie_root=root/'movies'
        movie_root.mkdir()
        os.environ.update(MEDIAHUB_CACHE_DB=str(root/'test.db'),MEDIA_ROOT=td,MOVIES_ROOT=str(movie_root))
        sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
        import app as a
        paths={}
        def add(db,title,year,uid,ext=None):
            p=movie_root/title
            p.mkdir();(p/'movie.mkv').write_bytes(b'video')
            paths[title]=str(p)
            db.execute("insert into library_cache(kind,item_key,title,path,year,has_file,catalog_source,external_id) values('movies',?,?,?,?,1,?,?)",
                (str(p),title,str(p),str(year),'tmdb' if ext else 'filesystem',str(ext or '')))
            db.execute('insert into title_owners values(?,?,?)',(str(p),uid,time.time()))
        with a.cache_db() as db:
            admin=db.execute("select id from accounts where login='admin'").fetchone()[0]
            other=db.execute("insert into accounts(login,password_hash) values('second','unused')").lastrowid
            for uid in (admin,other):
                db.execute("insert into account_sessions values(?,?,?)",(hashlib.sha256(str(uid).encode()).hexdigest(),uid,time.time()+900))
            for title,year in [('Форсаж',2001),('Двойной форсаж',2003),('Тройной форсаж: Токийский дрифт',2006),
                    ('Фильм',2001),('Фильм II',2002),('Нечто',2000),('Нечто снова',2002),('Город',2010),('Город 2',2011),
                    ('История',2020),('История II',2020),('Джентльмены',2021),('Люди',2003)]:
                add(db,title,year,admin)
            add(db,'Форсаж 5',2011,other)
            add(db,'Форсаж 6',2013,other)
            add(db,'Форсаж 4',2008,admin) # неподходящий год идентичного названия
            add(db,'Другая часть',2020,admin,721)
            add(db,'Часть закончена',2022,admin,722)
            db.execute("insert into api_cache values(?,?,?)",('franchise32|42',json.dumps([{'title':'Оригинал','externalId':721},
                    {'title':'Продолжение','externalId':722}]),'2026-01-01'))
            db.execute("insert into library_collections(kind,title) values('movies','Моя ручная')")
            for i,t in enumerate(('Город','Джентльмены')):
                db.execute("insert into library_collection_items values(1,?,?)",(paths[t],i))
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=a.app),base_url='http://testserver',
                                     headers={'X-MediaHub-Auth':'1'},cookies={'mh_session':str(admin)}) as c:
            def data(response):
                assert response.status_code==200,response.text
                return response.json()
            with patch.object(a,'external_request',side_effect=AssertionError('Сборка не использует сеть')):
                d=data(await c.post('/api/collections/auto',data={'enable':1}))
                assert d['added']==3,d
                result=data(await c.get('/api/collections'))
                by_title={x['title']:x for x in result['items']}
                assert result['autoEnabled']
                assert set(by_title)=={'Форсаж','Фильм','Оригинал','Моя ручная'},by_title.keys()
                fast=by_title['Форсаж']
                assert fast['auto'] and fast['id']<0
                assert [x['path'] for x in fast['items']]==[paths[x] for x in ('Форсаж','Двойной форсаж','Тройной форсаж: Токийский дрифт')]
                assert data(await c.post('/api/collections/auto',data={'enable':1}))['added']==0
                with a.cache_db() as db:
                    db.execute('insert into account_library values(?,?,?,?)',(admin,paths['Форсаж 5'],time.time(),'added'))
                result=data(await c.get('/api/collections'))
                new=next(x for x in result['items'] if x['title']=='Форсаж')
                assert new['id']==fast['id'] and new['items'][-1]['path']==paths['Форсаж 5']
                c.cookies.set('mh_session',str(other))
                result=data(await c.get('/api/collections'))
                assert len(result['items'])==1,result
                assert {x['path'] for x in result['items'][0]['items']}=={paths['Форсаж 5'],paths['Форсаж 6']}
                assert (await c.post(f"/api/collections/{fast['id']}/delete")).status_code in (403,404)
                data(await c.post('/api/collections/auto',data={'enable':0}))
                assert not data(await c.get('/api/collections'))['items']
                c.cookies.set('mh_session',str(admin))
                assert len(data(await c.get('/api/collections'))['items'])==4
                data(await c.post(f"/api/collections/{fast['id']}",data={'title':'Мой Форсаж'}))
                result=data(await c.get('/api/collections'))
                assert not next(x for x in result['items'] if x['title']=='Мой Форсаж')['auto']
                data(await c.post('/api/collections/auto',data={'enable':0}))
                result=data(await c.get('/api/collections'))
                assert not result['autoEnabled'] and set(x['title'] for x in result['items'])=={'Моя ручная','Мой Форсаж'}
                data(await c.post(f"/api/collections/{fast['id']}/delete"))
                data(await c.post('/api/collections/auto',data={'enable':1}))
                assert 'Форсаж' not in {x['title'] for x in data(await c.get('/api/collections'))['items']}
            assert all((Path(p)/'movie.mkv').read_bytes()==b'video' for p in paths.values())
            print('Проверено: франшизы, строгие номера, год, личные коллекции, автодобавление, ручные коллекции, отключение и сохранность файлов')


if __name__=='__main__':asyncio.run(main())
