"""Явная помощь с названием, отбор источников и сохранение проверенных псевдонимов."""
import asyncio,hashlib,httpx,json
from unittest.mock import AsyncMock
from check_discovery36 import setup
from bencode2 import bencode,bdecode

async def run():
    a=setup()
    a.direct34=real_direct
    a.search_base50=AsyncMock(return_value=dict(kind='all',library=[],catalog=[]))
    base=dict(title="Пример",originalTitle="Example",kind="tv",year="2024")
    merged=a.merge_titles50(dict(kind="all",library=[base.copy()],catalog=[dict(base,title="EXAMPLE",poster="cover"),dict(base,year="2009"),dict(base,kind="movies")]))
    assert len(merged["catalog"])==2 and merged['library'][0]['poster']=='cover'
    provider=AsyncMock(return_value={'text':json.dumps([dict(title='Example',kind='tv',year=2024),dict(title='Unknown',kind='tv',year=2000)])})
    a.plan_response39=provider
    async def verify(title,kind,year):
        return dict(items=[dict(base,source='TVmaze',url='https://example.org/1')])
    a.card_sources31=verify
    a.vision_settings49=lambda:dict(enabled=True,linked=True,searchEnabled=True)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=a.app),base_url='http://testserver',
            headers={'X-MediaHub-Auth':'1'},cookies={'mh_session':'offline-test'}) as c:
        url='/api/assistant/search?kind=all&q=Exampl'
        assert (await c.get(url)).json()['catalog']==[]
        provider.assert_not_awaited()
        found=(await c.get(url+'&assist=1')).json()['catalog']
        assert len(found)==1 and found[0]['title']=='Пример',found
        assert provider.await_count==1
        await c.get(url+'&assist=1')
        assert provider.await_count==1
    info={b'name':b'Example - Studio [WEB-DL 1080p]',b'files':[{b'length':12,b'path':[b'01.mkv']}],b'piece length':16384,b'pieces':b'X'*20}
    h=hashlib.sha1(bencode(info)).hexdigest()
    async def fake(url,*args):
        req=httpx.Request('GET',url)
        if 'app/search' in url:return httpx.Response(200,request=req,json=[{'id':42,'name':{'main':'Пример','english':'Example'},'alias':'example','year':2024}])
        if 'anime/releases/42' in url:return httpx.Response(200,request=req,json={'torrents':[{'label':'Example 1080p','quality':{'value':'1080p'},'magnet':'magnet:?xt=urn:btih:'+h}]})
        if '/file' in url:return httpx.Response(200,request=req,content=bencode({b'info':info}))
        raise AssertionError
    a.web_get34=fake;a.torrent_upload=AsyncMock()
    hint=dict(title='Пример',kind='anime',originalTitle='',year='2024')
    row=(await a.site35('anilibria.top',hint))[0]
    await a.web_grab34(row,'anime',0,0)
    assert bdecode(await a.torrent_upload.await_args.kwargs['file'].read())[b'info']==info
    a.priority35=AsyncMock(return_value=([],0))
    a.web_hits34=AsyncMock(return_value=['https://ru.wikipedia.org/wiki/test','https://kinopoisk.ru/1','https://x.fandom.com/title','https://rutube.ru/1','https://test.example/1'])
    a.web_page34=AsyncMock(return_value=[])
    report={}
    await a.direct34(dict(hint,_report38=report))
    assert a.web_page34.await_count==1 and not report
    print('OK: title dedup, remake retention, explicit provider, verified alias, source filtering')
if __name__=="__main__":
    import os,tempfile
    os.environ["MEDIAHUB_CACHE_DB"]=tempfile.mkdtemp()+"/test.db"
    from app import direct34 as real_direct
    asyncio.run(run())
