"""Локальный браузер, настоящая переадресация HTTP, имитация OpenAI."""
from check_discovery36 import setup
import asyncio,httpx,tempfile,time
from pathlib import Path
from unittest.mock import patch
from urllib.parse import urlsplit,parse_qs

async def run():
    """Проверить привязку к браузеру, профилю, состоянию и сессии."""
    a=setup()
    from scripts import chatgpt_plan as plan
    plan.ROOT=Path(tempfile.mkdtemp())/'test'
    with a.cache_db() as db:
        db.execute("update accounts set password_hash=? where login='admin'",(a.auth_password('testlogin'),))
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=a.app),base_url='https://testserver',headers={'X-MediaHub-Auth':'1'}) as hub,httpx.AsyncClient(trust_env=False,base_url='http://127.0.0.1:1455') as browser:
        start='/api/assistant/connect/browser'
        assert (await hub.post(start)).status_code==401
        hub.cookies.set('mh_session','offline-test')
        assert (await hub.post(start,headers={'Origin':'https://example.net'})).status_code==403
        with patch.object(plan,'complete_mobile') as complete:
            for denied in [True,False]:
                res=await hub.post(start)
                assert res.status_code==200,res.text
                link='/'+res.json()['entry']
                assert (await browser.get(link,headers={'Host':'testserver'})).status_code==403
                r=await browser.get(link)
                assert r.status_code==302 and r.headers['location'].startswith('https://auth.openai.com/')
                args=parse_qs(urlsplit(r.headers['location']).query)
                assert args['redirect_uri']==['http://127.0.0.1:1455/auth/callback']
                params=dict(state=args['state'][0],client_id='test',code='example')
                cb='/auth/callback'
                assert (await browser.get(cb,params={**params,'state':'bad'})).status_code==400
                assert (await browser.get(cb,params=params,headers={'Cookie':'none=1'})).status_code==400
                if denied:params['error']='access_denied'
                assert (await browser.get(cb,params=params)).status_code==(400 if denied else 200)
                for _ in range(50):
                    if a._BROWSER41 is None:break
                    await asyncio.sleep(.02)
                assert a._BROWSER41 is None
                assert complete.call_count==(0 if denied else 1)
    print('Browser login OK')
if __name__=='__main__':asyncio.run(run())
