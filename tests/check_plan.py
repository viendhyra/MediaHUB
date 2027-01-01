"""Локальный OAuth с одноразовыми тестовыми ключами без обращения к OpenAI."""
import asyncio, json, os, sys, tempfile, time
from pathlib import Path
from unittest.mock import patch
from urllib.parse import parse_qs,urlsplit,urlencode
import httpx,jwt
from cryptography.hazmat.primitives.asymmetric import rsa
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from scripts import chatgpt_plan as plan

def run():
    """Проверить реальный loopback, подпись, границы профиля, обновление и SSE."""
    key=rsa.generate_private_key(public_exponent=65537,key_size=2048)
    pub=json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(key.public_key()))
    pub.update(kid='test',alg='RS256',use='sig')
    args={}
    def endpoint(request):
        path=request.url.path
        if path.endswith('openid-configuration'):data=dict(issuer=plan.ISSUER,jwks_uri=plan.ISSUER+'/jwks',revocation_endpoint=plan.ISSUER+'/revoke')
        elif path=='/jwks':data=dict(keys=[pub])
        elif path.endswith('token'):
            form=parse_qs(request.content.decode())
            assert form['client_id']==['test-id']
            if form['grant_type']==['refresh_token']:
                data=dict(access_token='access2',refresh_token='refresh2',expires_in=1800)
            else:
                assert form['redirect_uri']==args['redirect_uri']
                assert args['code_challenge']==[plan.base64.urlsafe_b64encode(plan.hashlib.sha256(form['code_verifier'][0].encode()).digest()).decode().rstrip('=')]
                claims=dict(aud='test-id',iss=plan.ISSUER,nonce=args['nonce'][0],sub='owner',exp=time.time()+1800)
                data=dict(scope=plan.SCOPE,id_token=jwt.encode(claims,key,headers={'kid':'test'},algorithm='RS256'),access_token='access',refresh_token='refresh',expires_in=30)
        elif path.endswith('/models'):data={'models':[dict(slug='test-model',visibility='list')]}
        elif path.endswith('/responses'):
            body=json.loads(request.content)
            assert body['stream'] and not body['store'] and isinstance(body['input'],list)
            chunk=dict(type='output_text',text='result',annotations=[dict(type='url_citation',url='https://example.org/title',title='Title')])
            completed=dict(type='response.completed',response=dict(output=[dict(content=[chunk])]))
            return httpx.Response(200,text='data: '+json.dumps(completed)+'\n\n')
        elif path=='/revoke':return httpx.Response(200)
        else:raise AssertionError(path)
        return httpx.Response(200,json=data)
    orig=httpx.Client
    async_orig=httpx.AsyncClient
    def browser(message,**kwargs):
        if 'http://' not in message:return
        def visit():
            with orig(trust_env=False) as c:
                redir=c.get(message.split()[-1])
                args.update(parse_qs(urlsplit(redir.headers['location']).query))
                assert args['client_id']==[plan.DYNAMIC] and plan.SCOPE in args['scope'][0]
                res=c.get(plan.REDIRECT,params={'state':args['state'][0],'code':'test','client_id':'test-id'})
                assert res.status_code==200
        import threading
        threading.Thread(target=visit,daemon=True).start()
    with tempfile.TemporaryDirectory() as td:
        os.environ.update(MEDIAHUB_CACHE_DB=td+'/test.db',MEDIA_ROOT=td)
        import app
        plan.ROOT=Path(td)/'siwc'
        transport=httpx.MockTransport(endpoint)
        with patch.object(httpx,'Client',lambda **kwargs:orig(transport=transport,**kwargs)),patch.object(httpx,'AsyncClient',lambda **kwargs:async_orig(transport=transport,**kwargs)),patch.object(plan,'print',browser,create=True):
            plan.login(2)
            assert (plan.ROOT/'profile').stat().st_mode&0o777==0o600
            try:plan.session(3)
            except PermissionError:pass
            else:raise AssertionError('other user')
            assert plan.session(2)=='access2' and plan.read('profile')['refresh_token']=='refresh2'
            with app.cache_db() as db:
                db.execute("insert into accounts(id,login,password_hash,is_admin) values(2,'other',?,1)",(app.auth_password('temporary test'),))
                db.commit()
            app.AUTH_USER.set(dict(id=2,is_admin=True))
            result=asyncio.run(app.assistant_web32('test'))
            assert result['text']=='result' and result['links'][0]['title']=='Title'
            plan.logout()
            assert 'access_token' not in plan.read('profile')
            async def mobile():
                """Проверить привязку в той же сессии без передачи токенов в APK."""
                import hashlib
                with app.cache_db() as db:
                    db.execute("insert into accounts(id,login,password_hash,is_admin) values(3,'guest',?,0)",(app.auth_password('guest-test'),))
                    db.execute("insert into account_sessions values(?,?,?)",(hashlib.sha256(b'guest').hexdigest(),3,time.time()+900))
                    for raw in ['test-a','test-b']:
                        db.execute("insert into account_sessions values(?,?,?)",(hashlib.sha256(raw.encode()).hexdigest(),2,time.time()+900))
                    db.commit()
                async with async_orig(transport=httpx.ASGITransport(app=app.app),base_url='https://testserver') as client:
                    client.headers['Authorization']='Bearer test-a'
                    start='/api/assistant/connect/start';finish='/api/assistant/connect/finish'
                    client.headers['Authorization']='Bearer guest'
                    assert (await client.post(start,data={'port':24111})).status_code==403
                    assert (await client.get('/api/assistant/plan')).status_code==403
                    assert (await client.post('/api/assistant/web',data={'q':'demo'})).status_code==403
                    assert (await client.post(finish,data={})).status_code==403
                    client.headers['Authorization']='Bearer test-a'
                    assert (await client.post(start,data={'port':22})).status_code==422
                    first=(await client.post(start,data={'port':24111})).json()
                    flow=(await client.post(start,data={'port':24111})).json()
                    assert set(flow)=={'url','state'}
                    args.clear();args.update(parse_qs(urlsplit(flow['url']).query))
                    assert args['redirect_uri']==['http://127.0.0.1:24111/auth/callback']
                    assert args['client_id']==['test-id']
                    values=dict(port=24111,state=flow['state'],code='test',client_id='test-id')
                    for bad in [dict(state=first['state']),dict(port=24112),dict(state='x'*54)]:
                        assert (await client.post(finish,data={**values,**bad})).status_code==400
                    client.headers['Authorization']='Bearer test-b'
                    assert (await client.post(finish,data=values)).status_code==400
                    client.headers['Authorization']='Bearer test-a'
                    resp=await client.post(finish,data=values)
                    assert resp.json()=={'linked':True},resp.text
                    assert (await client.post(finish,data=values)).status_code==400
                    assert (await client.get('/api/assistant/plan')).json()==dict(linked=True,uid=2)
                    assert (await client.post(start,data={'port':24111})).status_code==409
            asyncio.run(mobile())
            print("OK: Android, redirects, session isolation, replay")
    print('OK: loopback, PKCE, OIDC, isolation, refresh, SSE, logout (mock)')
if __name__=='__main__':run()
