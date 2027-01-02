"""Команда из поиска: проверяем точный запрос провайдеру без сети и реальных данных."""
from check_discovery36 import setup
from PIL import Image
from unittest.mock import patch,AsyncMock
from pathlib import Path
import asyncio,base64,io,json,hashlib,httpx,time

async def run():
    a=setup()
    from scripts import chatgpt_plan as plan
    folder=a.MEDIA_ROOT/'tv'/'private-folder'
    folder.mkdir(parents=True)
    with a.cache_db() as db:
        db.execute('delete from library_cache')
        db.execute("update accounts set password_hash=? where login='admin'",(a.auth_password('local-test'),))
        uid=db.execute("select id from accounts where login='admin'").fetchone()[0]
        db.execute("insert into library_cache(kind,item_key,title,year,path,has_file,poster,overview) values('tv','demo','Тест','2024',?,1,'https://example.org/rating.png','Текст')",(str(folder),))
        db.execute('insert into title_owners values(?,?,?)',(str(folder),uid,0))
        db.execute('insert into account_library values(?,?,?,?)',(uid,str(folder),0,'own'))
        db.execute("insert into accounts(login,password_hash) values('member','test')")
        guest=db.execute("select id from accounts where login='member'").fetchone()[0]
        db.execute("insert into account_sessions values(?,?,?)",(hashlib.sha256(b'other-test').hexdigest(),guest,time.time()+900))
        db.commit()
    a.ARTWORK_ROOT.mkdir(exist_ok=True)
    sources=[];originals=[]
    for i,source in enumerate(['TMDB','TVmaze','Киноафиша']):
        url=f'https://example.org/{i}.jpg'
        img=Image.effect_noise((90,135),68).resize((800,1200))
        path=a.ARTWORK_ROOT/(hashlib.sha256(url.encode()).hexdigest()+'.img')
        img.save(path,'JPEG',quality=95,comment=b'private-folder')
        sources.append(dict(title='Тест',source=source,year='2024',poster=url,url='https://example.org/series/'+str(i)))
        originals.append(path.read_bytes())
    a.card_sources31=AsyncMock(return_value={'items':sources})
    a.live_filesystem_items_cached=lambda kind:[]
    a.schedule_library_detail_warm=lambda *args:None
    calls=[]
    def provider(req):
        assert req.headers['authorization']=='Bearer fake'
        if req.url.path.endswith('/models'):
            return httpx.Response(200,json={'models':[dict(visibility='list',slug='test-mini',input_modalities=['image','text'])]})
        assert req.url.path.endswith('/responses')
        payload=json.loads(req.content)
        assert not payload.get('tools') and payload['store']==False
        content=payload['input'][0]['content']
        assert len(content)==2 and content[1]['detail']=='low'
        prompt=json.loads(content[0]['text'])
        assert prompt==dict(title='Тест',year='2024',kind='tv',count=3),prompt
        jpeg=base64.b64decode(content[1]['image_url'].split(',',1)[1])
        assert len(jpeg)<=49152 and b'private-folder' not in jpeg
        assert Image.open(io.BytesIO(jpeg)).size==(320,480)
        calls.append(len(jpeg))
        answer=dict(type='response.completed',response=dict(output=[dict(content=[dict(type='output_text',text='3')])]))
        return httpx.Response(200,text='data: '+json.dumps(answer)+'\n\n')
    client=httpx.AsyncClient
    async with client(transport=httpx.ASGITransport(app=a.app),base_url='http://testserver',
            headers={'X-MediaHub-Auth':'1'},cookies={'mh_session':'offline-test'}) as c:
        async def task(q):
            r=await c.post('/api/assistant/task',data={'q':q})
            assert r.status_code==200,r.text
            await a._TASKS37[uid][0]
            return (await c.get('/api/assistant/task')).json()
        with patch.object(plan,'read',return_value={'uid':uid,'access_token':'fake'}),patch.object(plan,'session',return_value='fake'),patch.object(httpx,'AsyncClient',side_effect=lambda **kw:client(transport=httpx.MockTransport(provider),**kw)):
            assert (await c.get('/api/assistant/vision')).json()==dict(enabled=True,linked=True,searchEnabled=True)
            assert (await c.post('/api/assistant/vision',data={'enabled':0},headers={'Origin':'https://other.invalid'})).status_code==403
            data=await task('Наведи порядок в сериалах')
            assert data['judged']==1 and data['sent']==1 and data['added']==1,data
            data=await task('Навести порядок')
            assert data['reused']==1 and data['sent']==0 and len(calls)==1,data
            item=(await c.get('/api/library-cached?kind=tv')).json()[0]
            assert (await c.get(item['poster'])).content==originals[2]
            assert 'Медиатека:' in (await c.post('/api/assistant/task',data={'q':'Сколько свободного места?'})).json()['message']
            assert 'Активных загрузок нет' in (await c.post('/api/assistant/task',data={'q':'Покажи загрузки'})).json()['message']
            # No stale visual choice, no retry loop when the provider fails.
            with a.cache_db() as db:
                db.execute("delete from api_cache where cache_key like 'judge49:%'")
                db.commit()
            with patch.object(a,'plan_response39',AsyncMock(side_effect=RuntimeError('test'))) as offline:
                data=await task('Наведи порядок')
                assert data['blocked'] and data['sent']==1 and offline.await_count==1,data
            with patch.object(a,'plan_response39',AsyncMock(return_value={'text':'0'})):
                data=await task('Наведи порядок')
                assert data['review'] and not data['added']
            with a.cache_db() as db:
                db.execute("delete from api_cache where cache_key like 'judge49:%'")
                db.execute("insert into manual_meta(path,kind,title,year,poster) values(?,?,?,?,?)",(str(folder),'tv','Тест','2024',item['poster']))
                db.commit()
            data=await task('Наведи порядок')
            assert data['manual']==1 and not data['sent'],data
            with a.cache_db() as db:
                for n in range(13):
                    dest=folder.parent/str(n)
                    dest.mkdir()
                    db.execute("insert into library_cache(kind,item_key,title,year,path,has_file) values('tv',?,?,?, ?,1)",(str(n),f"Пример {n}","2020",str(dest)))
                    db.execute('insert into title_owners values(?,?,?)',(str(dest),uid,0))
                    db.execute('insert into account_library values(?,?,?,?)',(uid,str(dest),0,'own'))
                db.commit()
            async def catalogue(q,kind,year):
                return dict(items=[dict(sources[0],title=q,year=year)])
            with patch.object(a,'card_sources31',side_effect=catalogue),patch.object(a,'plan_response39',AsyncMock(return_value={'text':'1'})) as limited:
                data=await task('Наведи порядок в сериалах')
                assert data['limited'] and data['sent']==12 and limited.await_count==12,data
            with a.cache_db() as db:
                db.execute("delete from library_cache where item_key!='demo'")
                db.commit()
            assert not (await c.post('/api/assistant/vision',data={'enabled':0})).json()['enabled']
            data=await task('Наведи порядок')
            assert not data['visual'] and data['sent']==0 and len(calls)==1
            assert (await c.post('/api/assistant/task',data={'q':'Удали все карточки'})).status_code==400
            c.cookies.set('mh_session','other-test')
            assert (await c.get('/api/assistant/vision')).status_code==403
            assert (await c.post('/api/assistant/vision',data={'enabled':1})).status_code==403
    print('OK 3 candidates:',sum(map(len,originals)),'->',calls,'bytes; admin, API, cache, settings, original quality')
if __name__=='__main__':asyncio.run(run())
