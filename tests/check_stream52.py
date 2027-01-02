"""Подтверждённый ответ без повтора запроса; не показывать оборванный поток."""
from check_discovery36 import setup
from unittest.mock import patch
import json,httpx,asyncio
async def run():
    a=setup()
    from scripts import chatgpt_plan as plan
    client=httpx.AsyncClient
    calls=[]
    def mock(req):
        if req.url.path.endswith('/models'):
            return httpx.Response(200,json={'models':[{'visibility':'list','slug':'demo'}]})
        calls.append(1)
        if isinstance(answer,dict):return httpx.Response(200,json=answer)
        return httpx.Response(200,text=''.join('data: '+json.dumps(x)+'\n\n' for x in answer))
    with patch.object(a,'assistant_owner32',lambda:1),patch.object(plan,'session',lambda uid:'dummy'),patch.object(httpx,'AsyncClient',lambda **kw:client(transport=httpx.MockTransport(mock),**kw)):
        ref=dict(type='url_citation',url='https://example.org/1',title='Тест')
        answer=[dict(type='response.output_text.delta',delta='Ответ'),dict(type='response.output_text.annotation.added',annotation=ref),dict(type='response.completed',response={'output':[]})]
        r=await a.plan_response39('demo',False)
        assert r['text']=='Ответ' and len(r['links'])==1 and len(calls)==1
        answer.pop()
        try:await a.plan_response39('demo',False)
        except a.HTTPException as e:assert e.status_code==502
        else:raise AssertionError()
        answer={'output':[dict(content=None),dict(content=[dict(type='output_text',text='OK')])]}
        assert (await a.plan_response39('demo',True))['text']=='OK'
        assert len(calls)==3
    print('OK: delta with completion, interrupted stream, JSON')
asyncio.run(run())
