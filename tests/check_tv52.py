"""Два клиента, явное подтверждение и одноразовый секрет ТВ."""
from check_discovery36 import setup
import asyncio,httpx,time,hashlib
async def run():
    a=setup()
    opts=dict(transport=httpx.ASGITransport(app=a.app),base_url='http://testserver',headers={'X-MediaHub-Auth':'1'})
    root='/api/auth/tv/'
    async with httpx.AsyncClient(**opts) as tv,httpx.AsyncClient(**opts,cookies={'mh_session':'offline-test'}) as phone:
        assert (await phone.get('/tv-login')).status_code==200
        assert (await phone.get('/static/tv-login.js')).status_code==200
        assert (await tv.post(root+'start',headers={'origin':'https://example.org'})).status_code==403
        async def start():
            r=await tv.post(root+'start')
            assert r.status_code==200,r.text
            return r.json()
        async def poll(x):return await tv.post(root+'poll',data={'poll':x['poll']})
        x=await start()
        payload=dict(code=x['code'],approve=1)
        assert (await tv.post(root+'confirm',data=payload)).status_code==401
        r=await phone.post(root+'confirm',data=dict(code=x['code']))
        assert r.json()['display']==x['display'] and not r.json()['approved'] and x['poll'] not in r.text
        assert (await poll(x)).json()=={'pending':True}
        assert (await phone.post(root+'confirm',data=payload)).json()['approved']
        assert (await phone.post(root+'confirm',data=payload)).status_code==410
        pair=await asyncio.gather(poll(x),poll(x))
        assert sorted(r.status_code for r in pair)==[200,410]
        info=next(r.json() for r in pair if r.status_code==200)
        assert info['token']!='offline-test'
        assert (await tv.get('/api/auth/me',headers={'Authorization':'Bearer '+info['token']})).json()['login']=='admin'
        y=await start()
        with a.cache_db() as db:
            db.execute('update tv_login52 set expires=0');db.commit()
        assert (await poll(y)).status_code==410
        z=await start()
        await phone.post(root+'confirm',data=dict(code=z['code'],approve=1))
        await phone.post('/api/auth/logout')
        assert (await poll(z)).status_code==410
        print('TV OK: preview, auth, race, replay, expiry, logout')
asyncio.run(run())
