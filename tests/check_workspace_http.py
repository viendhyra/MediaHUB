"""Изолированная проверка API Workspace на временной базе и томе."""
import asyncio
import hashlib
import os
import sys
import tempfile
import types
from pathlib import Path

import httpx


async def main():
    """Проверить разблокировку, загрузку, список и скачивание без сервера."""
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as name:
        root = Path(name)
        os.environ["MEDIAHUB_CACHE_DB"] = str(root / "mediahub.db")
        os.environ["MEDIA_ROOT"] = str(root / "media")
        sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
        (root / "workspace").mkdir()
        if os.name == "nt":
            sys.modules.setdefault("fcntl", types.ModuleType("fcntl"))
        import fastapi.routing
        import starlette.routing
        if not hasattr(fastapi.routing.APIRouter, "add_event_handler"):
            original = starlette.routing.Router.__init__
            def compatible_router(self, *args, **kwargs):
                """Обойти несовместимость локальных FastAPI и Starlette только в тесте."""
                return original(self, *args, **{k:v for k,v in kwargs.items() if k not in {"on_startup", "on_shutdown"}})
            starlette.routing.Router.__init__ = compatible_router
            fastapi.routing.APIRouter.add_event_handler = lambda self, *args, **kwargs: None
        import app as portal
        if not hasattr(portal.app, "max_body_size"):
            portal.app.max_body_size = None
        portal.workspace_storage_status = lambda include_candidates=True: {"ready":True,"configured":True,"root":str(root / "workspace")}
        with portal.cache_db() as con:
            user = con.execute("select id from accounts where login='admin'").fetchone()
            token = "browser-session-token-for-workspace-test"
            con.execute("insert into account_sessions values(?,?,?)", (hashlib.sha256(token.encode()).hexdigest(), user["id"], portal.time.time()+3600))
            con.commit()
        transport = httpx.ASGITransport(app=portal.app)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver", cookies={"mh_session":token}, timeout=15) as client:
            headers = {"X-MediaHub-Auth":"1"}
            status = await client.get("/api/workspace/status")
            assert status.status_code == 200 and status.json()["unlocked"] is False, status.text
            project={"area":"files","path":"Test","action":"status"}
            denied=await client.post("/api/workspace/project",data=project,headers=headers)
            assert denied.status_code==423,denied.text
            unlock = await client.post("/api/workspace/unlock", data={"password":"admin"}, headers=headers)
            assert unlock.status_code == 200, unlock.text
            upload = await client.post("/api/workspace/upload", params={"area":"files","name":"пример.txt"}, content="Привет MediaHub".encode(), headers=headers)
            assert upload.status_code == 200, upload.text
            duplicate = await client.post("/api/workspace/upload", params={"area":"files","name":"пример.txt"}, content=b"replace", headers=headers)
            assert duplicate.status_code == 409, duplicate.text
            items = await client.get("/api/workspace/items", params={"area":"files"})
            assert items.status_code == 200 and items.json()["items"][0]["name"] == "пример.txt", items.text
            content = await client.get("/api/workspace/content", params={"area":"files","path":"пример.txt"})
            assert content.status_code == 200 and content.content == "Привет MediaHub".encode(), content.text
            photo = await client.post("/api/workspace/upload", params={"area":"photos","name":"кадр.png"}, content=b"\x89PNG\r\n\x1a\nphoto", headers=headers)
            assert photo.status_code == 200, photo.text
            photos = await client.get("/api/workspace/items", params={"area":"photos"})
            assert photos.status_code == 200 and photos.json()["items"][0]["name"] == "кадр.png", photos.text
            folder=await client.post("/api/workspace/folder",data={"area":"files","name":"Test"},headers=headers)
            assert folder.status_code==200,folder.text
            repo=await client.post("/api/workspace/project",data=project,headers=headers)
            assert repo.status_code==200,repo.text
            commit=await client.post("/api/workspace/project",data={**project,"action":"commit","expected":repo.json()["token"],"message":"first"},headers=headers)
            assert commit.status_code==200,commit.text
            upload=await client.post("/api/workspace/upload",params={"area":"files","parent":"Test","name":"code.py"},content=b"print(1)",headers=headers)
            assert upload.status_code==200,upload.text
            changes=await client.post("/api/workspace/project",data=project,headers=headers)
            assert changes.json()["changes"][0]["kind"]=="A",changes.text
            ls=await client.get("/api/workspace/items",params={"area":"files"})
            assert any(r.get("project") for r in ls.json()["items"]),ls.text
            print("Git API: locked, init, commit, upload and status OK")
            print("Workspace HTTP: разблокировка, загрузка, список и скачивание работают")


if __name__ == "__main__":
    asyncio.run(main())
