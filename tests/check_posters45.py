"""Проверка подбора постеров через API библиотеки без сетевых запросов."""
from check_discovery36 import setup
from pathlib import Path
from unittest.mock import AsyncMock
from PIL import Image
from fastapi.responses import FileResponse
import json,httpx,asyncio

async def run():
    a=setup()
    root=a.MEDIA_ROOT
    folder=root/'Люпен'
    folder.mkdir()
    with a.cache_db() as db:
        uid=db.execute("select id from accounts where login='admin'").fetchone()[0]
        db.execute("delete from library_cache")
        db.execute("insert into library_cache(kind,item_key,title,year,path,has_file,poster,extra_json) values('tv','lupin','Люпен','2021',?,1,?,?)",
                   (str(folder),'/api/jellyfin-image/abcd',json.dumps({'originalTitle':'Lupin'})))
        db.execute("insert into account_library values(?,?,?,?)",(uid,str(folder),0,'own'))
        db.execute("insert into title_owners values(?,?,?)",(str(folder),uid,0))
        db.commit()
    pictures={'small':(130,190),'frame':(1280,720),'cover':(800,1200),'flat':(700,1050),'basic':(350,525)}
    for key,size in pictures.items():
        im=Image.effect_noise((100,150),60).resize(size) if key!='flat' else Image.new('RGB',size,'black')
        im.save(root/(key+'.jpg'))
    assert a.poster_score45(root/'cover.jpg')>a.poster_score45(root/'basic.jpg')>0
    for name in ('small','frame','flat'):assert not a.poster_score45(root/(name+'.jpg'))
    a.jellyfin_image=AsyncMock()
    a.jellyfin_image.return_value=a.Response(content=(root/'frame.jpg').read_bytes())
    async def photo(url):return FileResponse(root/Path(url).name)
    a.artwork=photo
    def card(title,source,key,year='2021'):
        return dict(title=title,source=source,year=year,poster='https://example.org/'+key+'.jpg',url='https://example.org/series/'+key)
    async def sources(q,k,y):
        if q=='Люпен':return dict(items=[card(q,'TMDB','small'),card(q,'Киноафиша','frame'),card(q,'TVmaze','basic','2018')])
        assert q=='Lupin'
        return dict(items=[dict(card(q,'TVmaze','cover'),backdrop='https://example.org/frame.jpg')])
    a.card_sources31=AsyncMock(side_effect=sources)
    a.family_torrents=AsyncMock(return_value=[])
    a.live_filesystem_items_cached=lambda kind:[]
    a.schedule_library_detail_warm=lambda *args:None
    assert not (await a.cover_candidate45('https://example.org/rating.png'))[0]
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=a.app),base_url='http://testserver',
        headers={'X-MediaHub-Auth':'1'},cookies={'mh_session':'offline-test'}) as c:
        r=await c.post('/api/assistant/task',data={'q':'Проверить обложки сериалов'})
        assert r.status_code==200,r.text
        await a._TASKS37[uid][0]
        report=(await c.get('/api/assistant/task')).json()
        assert report['added']==1,report
        result=(await c.get('/api/library-cached?kind=tv')).json()
        url=result[0]['poster']
        assert url.startswith(a.PIN_PREFIX),result
        assert result[0]['backdrop'].startswith(a.PIN_PREFIX) and result[0]['backdrop']!=url
        assert (await c.get(url)).content==(root/'cover.jpg').read_bytes()
        again=await a.art_data37('','','tv',str(folder),audit=True)
        assert not again['changed'] and a.card_sources31.await_count==2
        with a.cache_db() as db:
            x=dict(path=str(folder),title='Люпен',year='2021',kind='tv',manualMetadata=True,poster='/api/jellyfin-image/abcd')
            a.library_art37(db,[x])
            assert x['poster']=='/api/jellyfin-image/abcd'
        # Добавить тайтл через тот же HTTP-маршрут, что и клиент. Агент не ждёт окончания скачивания.
        h='a'*40
        posts=[]
        def handler(req):
            if req.url.path.endswith('/preferences'):return httpx.Response(200,json={'temp_path_enabled':False})
            if req.url.path.endswith('/info'):return httpx.Response(200,json=[{'hash':h,'name':'Lupin.2021.S01'}] if posts else [])
            assert req.url.path.endswith('/add')
            posts.append(1)
            return httpx.Response(200,text='Ok.')
        async def login():return httpx.AsyncClient(transport=httpx.MockTransport(handler))
        a.qbit_login=login
        a.INBOX_ROOT=root/'inbox'
        (a.INBOX_ROOT/'tv').mkdir(parents=True)
        a.enrich_page_meta=AsyncMock(side_effect=lambda seed,**kwargs:seed)
        with a.cache_db() as db:
            db.execute("delete from api_cache where cache_key like 'art45:%'")
            db.commit()
        req=await c.post('/api/torrent-upload',data=dict(category='tv',magnet='magnet:?xt=urn:btih:'+h,media_title='Люпен',media_year='2021',media_original='Lupin'))
        assert req.status_code==200,req.text
        if h in a._DOWNLOAD_ART45:await a._DOWNLOAD_ART45[h]
        with a.cache_db() as db:
            row=db.execute('select * from download_meta where hash=?',(h,)).fetchone()
            assert row and row['poster']==url,row
            assert db.execute('select status from download_jobs where hash=?',(h,)).fetchone()[0]=='downloading'
            db.execute("update download_jobs set status='organized',final_path=? where hash=?",(str(folder),h))
            item=dict(path=str(folder),title='Люпен',year='2021',kind='tv')
            a.player_restore_cards(db,[item])
            assert item['poster']==url and item['backdrop']==result[0]['backdrop'],item
        print("OK: /api/torrent-upload -> background art -> transfer -> restored library")
    print('OK: poster quality, original title, audit, library API, pinned image, manual lock and cache')
if __name__=='__main__':asyncio.run(run())
