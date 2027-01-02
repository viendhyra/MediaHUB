"""Проверка передачи данных .torrent без обращения к сети."""
from check_discovery36 import setup
from bencode2 import bencode,bdecode
from unittest.mock import AsyncMock
import hashlib,httpx,asyncio,time

async def run():
    a=setup()
    d={b'name':b'Example.2024.1080p.mkv',b'length':1,b'piece length':16384,b'pieces':b'x'*20}
    url='https://example.org/file.torrent'
    async def fetch(*args):
        return httpx.Response(200,content=bencode({b'info':d,b'url-list':b'https://bad.example/x',b'announce':b'https://bad.example/t'}),request=httpx.Request('GET',url))
    a.web_get34=fetch
    a.torrent_upload=AsyncMock(return_value={'ok':True})
    item=dict(guid=url,checkedAt=time.time(),cardTitle='Example',cardYear='2024',originalTitle='')
    for payload in [item,dict(item,metadataUrl46=url,guid='magnet:?xt=urn:btih:'+hashlib.sha1(bencode(d)).hexdigest())]:
        await a.web_grab34(payload,'movies',0,0)
        args=a.torrent_upload.await_args.kwargs
        assert not args['magnet'] and bdecode(await args['file'].read())=={b'info':d}
    ani=dict(item,sourcePage="https://anilibria.top/anime/releases/release/example",guid="magnet:?xt=urn:btih:"+hashlib.sha1(bencode(d)).hexdigest())
    async def ani_fetch(link,*args):
        assert link=="https://anilibria.top/api/v1/anime/torrents/"+hashlib.sha1(bencode(d)).hexdigest()+"/file"
        return httpx.Response(200,content=bencode({b'info':d}),request=httpx.Request("GET",link))
    a.web_get34=ani_fetch
    await a.web_grab34(ani,'anime',1,0)
    assert a.torrent_upload.await_args.kwargs['file'] is not None
    a.web_get34=fetch
    for bad in [dict(item,metadataUrl46=url,guid='magnet:?xt=urn:btih:'+'a'*40),item]:
        if bad is item:d[b'private']=1
        try:await a.web_grab34(bad,'movies',0,0)
        except a.HTTPException as e:assert e.status_code==422
        else:raise AssertionError
    assert a.torrent_upload.await_count==3
    rows=[dict(state='metaDL',hash='')]
    await a.qb_diagnostics39(None,rows)
    assert 'список файлов' in rows[0]['problem']
    print('OK: metadata kept, external URLs removed, mismatch/private rejected, metaDL explained')
if __name__=='__main__':asyncio.run(run())
