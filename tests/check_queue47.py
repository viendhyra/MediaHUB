"""Два metaDL, удаление из приложения и извне, опоздавшие ответы и перенос."""
import asyncio,httpx
from check_discovery36 import setup
from urllib.parse import parse_qs

async def run():
    a=setup()
    # Реальный код живой очереди вместо подмены из общей фикстуры.
    a.family_torrents=original
    h1,h2,h3='1'*40,'2'*40,'3'*40
    rows=[dict(hash=h,state='metaDL',name=h,progress=0,category='anime') for h in (h1,h2)]
    with a.cache_db() as db:
        for h,state in [(h1,'downloading'),(h2,'downloading'),(h3,'moving')]:
            db.execute("insert into download_jobs(hash,kind,status,media_title,season) values(?,'anime',?,?,1)",(h,state,'Test '+h[0]))
        db.commit()
    def handler(req):
        if req.url.path.endswith('/info'):return httpx.Response(200,json=rows)
        if req.url.path.endswith('/delete'):
            assert parse_qs(req.content.decode())=={'hashes':[h1],'deleteFiles':['false']}
            rows.pop(0)
            return httpx.Response(200)
        return httpx.Response(200,json=[])
    async def login():return httpx.AsyncClient(transport=httpx.MockTransport(handler))
    a.qbit_login=login
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=a.app),base_url='http://testserver',
        headers={'X-MediaHub-Auth':'1'},cookies={'mh_session':'offline-test'}) as c:
        async def home():
            r=await c.get('/api/downloads/active')
            assert r.status_code==200,r.text
            return {x['hash'] for x in r.json()}
        assert await home()=={h1,h2,h3}
        epoch=a.FAMILY_TORRENTS['epoch']
        old=rows.copy()
        stamp=(await c.get('/api/changes')).json()
        result=await c.post('/api/download-action',data={'hashes':h1,'action':'delete'})
        assert result.json()['ok'],result.text
        assert stamp!=(await c.get('/api/changes')).json()
        a.family_queue_snapshot47(old,epoch)
        assert await home()=={h2,h3}
        rows.clear()
        assert (await c.get('/api/downloads')).json()['items']==[]
        assert await home()=={h3}
        with a.cache_db() as db:
            assert db.execute('select status from download_jobs where hash=?',(h1,)).fetchone()[0]=='removed'
    print('OK: confirmed removal, late reply, empty external queue and moving preserved')

if __name__=='__main__':
    import os,tempfile
    os.environ['MEDIAHUB_CACHE_DB']=tempfile.mkdtemp()+'/test.db'
    import app
    original=app.family_torrents
    asyncio.run(run())
