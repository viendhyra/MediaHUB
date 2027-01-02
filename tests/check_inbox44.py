"""Проверки реального POST портала с тестовым qBittorrent и временным хранилищем."""
from check_discovery36 import setup
from pathlib import Path
from unittest.mock import patch,AsyncMock
import asyncio,json,httpx,tempfile,urllib.parse
import system_setup as s

async def main():
    a=setup()
    b=a.MEDIA_ROOT/"inbox"
    a.INBOX_ROOT=b
    paths=s.inbox_paths(b)
    for d in paths.values():d.mkdir(parents=True)
    cats={"anime":{"savePath":""},"tv":{"savePath":""}}
    prefs={"save_path":"/var/lib/qbittorrent/qBittorrent/downloads","auto_tmm_enabled":False,
           "temp_path_enabled":True,"temp_path":"/var/lib/qbittorrent/qBittorrent/downloads/temp"}
    changes=[]
    tasks=[{"name":"old"}]
    def api(route,**kw):
        if not kw:return {"app/preferences":prefs,"torrents/categories":cats,"torrents/info":tasks}[route]
        changes.append(route)
        if route=="app/setPreferences":prefs.update(json.loads(kw["json"]))
        else:cats[kw["category"]]={"savePath":kw["savePath"]}
    with patch.object(s,"log"):
        s.sync_download_paths(api,paths)
    assert not changes
    tasks.clear()
    s.sync_download_paths(api,paths)
    assert prefs["auto_tmm_enabled"] and not prefs["temp_path_enabled"]
    assert prefs["save_path"]==str(b/"manual") and all(cats[k]["savePath"]==str(d) for k,d in paths.items())
    changes.clear()
    s.sync_download_paths(api,paths)
    assert not changes
    posted=[]
    h="a"*40
    def handler(req):
        if req.url.path.endswith("/preferences"):return httpx.Response(200,json=prefs)
        if req.url.path.endswith("/info"):return httpx.Response(200,json=[{"hash":h,"name":"Example"}] if posted else [])
        assert req.url.path.endswith("/add")
        posted.append(urllib.parse.parse_qs(req.content.decode()))
        return httpx.Response(200,text="Ok.")
    async def login():return httpx.AsyncClient(transport=httpx.MockTransport(handler))
    a.qbit_login=login
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=a.app),base_url="http://testserver",
                headers={"X-MediaHub-Auth":"1"},cookies={"mh_session":"offline-test"}) as c:
        data={"category":"tv","magnet":"magnet:?xt=urn:btih:"+h+"&dn=Example"}
        r=await c.post("/api/torrent-upload",data=data)
        assert r.status_code==200,r.text[:300]
        assert posted[0]["savepath"]==[str(b/"tv")] and posted[0]["autoTMM"]==["false"]
        for unsafe in (Path("/mnt/absent-mediahub-44/inbox"), b/"bad"):
            a.INBOX_ROOT=unsafe
            if unsafe.parent==b:unsafe.symlink_to(b)
            r=await c.post("/api/torrent-upload",data=data)
            assert r.status_code==409,r.text
        a.INBOX_ROOT=b
        prefs["temp_path_enabled"]=True
        r=await c.post("/api/torrent-upload",data=data)
        assert r.status_code==409 and len(posted)==1
    prefs["temp_path_enabled"]=False
    assert (await a._watch_autograb({"category":"anime"},[{"type":"magnet","url":data["magnet"].replace(h,"b"*40)}]))[0]
    assert posted[-1]["savepath"]==[str(b/"anime")]
    assert (await a._grab_release_direct({"magnetUrl":data["magnet"]},"movies"))[0]
    assert posted[-1]["savepath"]==[str(b/"movies")]
    with patch.object(s,"managed_qbit",return_value=True),patch.object(s.os,"geteuid",return_value=0),patch.object(s,"ensure_state_dir"),patch.object(s,"LOCK_FILE",b/"lock"),patch.object(s,"media_root",return_value=b.parent),patch.object(s,"systemctl_active",return_value=True),patch.object(s,"configure_local_downloads") as configure,patch.object(s,"unit_exists",return_value=False) as exists,patch.object(s,"run") as run,patch.object(Path,"exists",return_value=True),patch.object(Path,"write_text") as write:
        s.repair_download_installation()
        assert write.call_count==2 and configure.called
        run.assert_any_call(["systemctl","enable","--now","mediahub-organizer.timer"])
        exists.return_value=True
        s.repair_download_installation()
        assert write.call_count==2
    print("OK: migration, busy queue, categories, API, watch, direct, temp, missing mount, timer")
if __name__=="__main__":asyncio.run(main())
