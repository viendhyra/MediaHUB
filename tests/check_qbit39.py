"""Проверка двух маршрутов диагностики и чтения без внешней сети."""
from check_discovery36 import setup
import time,asyncio,json,httpx
from unittest.mock import AsyncMock

def mock39(a):
    """Имитация Web API и ответа модели."""
    def handler(r):
        if r.url.path.endswith('/info'):data=[dict(name='Demo',hash='a'*40,state='error'),dict(name='Lost',hash='b'*40,state='missingFiles')]
        elif r.url.path.endswith('/main'):data=[dict(message='File error "Demo" No space left on device /private/secret',timestamp=int(time.time()),type=8)]
        else:data=[dict(status=4,msg='timeout https://secret')]
        return httpx.Response(200,json=data)
    async def login():
        return httpx.AsyncClient(transport=httpx.MockTransport(handler))
    a.qbit_login=login
    a.fetch_page_resource=AsyncMock(return_value=(httpx.Response(200,request=httpx.Request('GET','https://example.org/movie'),text='<html><script>secret</script><h1>Маяк</h1><p>Премьера 1997</p><p>Всего серий: 12</p></html>'),None))
    a.plan_response39=AsyncMock(return_value={'text':json.dumps(dict(title=['Маяк','Маяк'],year=['1997','Премьера 1997'],overview=['ложь','ложь'],episodes=['12','Всего серий: 12']))})
    with a.cache_db() as db:db.execute("update accounts set password_hash=? where login='admin'",(a.auth_password('testlogin'),))

async def run():
    """Проверить авторизацию, удаление секретов и вымышленных фактов."""
    a=setup();mock39(a)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=a.app),base_url='http://testserver',headers={'X-MediaHub-Auth':'1'},cookies={'mh_session':'offline-test'}) as c:
        r=await c.get('/api/downloads')
        assert 'secret' not in r.text and 'Нет места' in r.text and 'Истекло' in r.text and 'Файлы не найдены' in r.text,r.text
        assert r.json()['reports']
        assert (await c.get('/api/version')).json()['version']==open('VERSION.txt').read().strip()
        for path,key in [('library/card-search','url'),('torrent-page-preview','page_url')]:
            r=await c.post('/api/'+path,data={key:'https://example.org/movie','reader':'gpt'})
            assert r.status_code==200,r.text
            card=r.json()['meta'] if key=='page_url' else r.json()['items'][0]
            assert card['episodes']==12 and card['year']=='1997' and 'ложь' not in r.text
            assert 'secret' not in a.plan_response39.call_args.args[0]
        from unittest.mock import patch
        from scripts import chatgpt_plan
        with a.cache_db() as db:uid=db.execute("select id from accounts where login='admin'").fetchone()[0]
        for who,fail in [(uid,False),(uid+1,False),(None,False),(uid,True)]:
            with patch.object(chatgpt_plan,'read',return_value={'uid':who,'access_token':'fixture'}):
                a.plan_response39.reset_mock()
                a.plan_response39.side_effect=a.HTTPException(429,'limit') if fail else None
                for path,key in [('library/card-search','url'),('torrent-page-preview','page_url')]:
                    r=await c.post('/api/'+path,data={key:'https://example.org/movie'})
                    assert r.status_code==200,r.text
                    item=r.json()['meta'] if key=='page_url' else r.json()['items'][0]
                    assert item.get('reader39') if who==uid and not fail else item.get('notice40'),item
                assert a.plan_response39.await_count==(2 if who==uid else 0)
        a.qbit_login=AsyncMock(return_value=None)
        assert (await c.get('/api/downloads')).json()['error']
        print('OK')
if __name__=='__main__':asyncio.run(run())
