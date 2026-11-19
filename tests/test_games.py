"""Игровой импорт: архивы, права карточек, изоляция файлов и запуск."""
import ast,hashlib,io,json,os,re,stat,tempfile,threading,unittest,zipfile
from pathlib import Path
from unittest.mock import patch,AsyncMock
from fastapi import FastAPI,WebSocket,WebSocketDisconnect
from fastapi.testclient import TestClient
from fastapi.responses import HTMLResponse
from test_accounts import portal,AccountTests

portal.__dict__.update(zipfile=zipfile,tempfile=tempfile,stat=stat,GAMES_IMPORT_LOCK=threading.Lock(),GAMES_CONTROL_CONNECTIONS={},WebSocket=WebSocket,WebSocketDisconnect=WebSocketDisconnect,games_app=FastAPI())
tree=ast.parse((Path(__file__).parents[1]/'app.py').read_text(encoding='utf-8'))
nodes=[n for n in tree.body if isinstance(n,(ast.FunctionDef,ast.AsyncFunctionDef)) and n.name.startswith('games_')]
exec(compile(ast.Module(body=nodes,type_ignores=[]),'app.py','exec'),portal.__dict__)
portal.APP_VERSION='test'
portal.HTMLResponse=HTMLResponse
portal.BASE_DIR=Path(__file__).parents[1]


def package(extra=None,entry='web/index.html',bad_hash=False,adapter='html'):
    """Собрать настоящий минимальный пакет и при необходимости испортить его."""
    files={'manifest.json':json.dumps({'format_version':'1.0','game_id':'source-id','title':'Проверка','entrypoint':entry,'adapter_id':adapter}).encode(),
        entry:b'<!doctype html><html><h1>Game works</h1></html>'}
    files.update(extra or {})
    integrity={n:hashlib.sha256(b).hexdigest() for n,b in files.items()}
    if bad_hash:integrity[entry]='0'*64
    files['integrity.json']=json.dumps({'algorithm':'sha256','files':integrity}).encode()
    out=io.BytesIO()
    with zipfile.ZipFile(out,'w') as z:
        for name,content in files.items():z.writestr(name,content)
    return out.getvalue()


class GamesTests(unittest.TestCase):
    login=AccountTests.login
    setUp=AccountTests.setUp
    tearDown=AccountTests.tearDown

    def upload(self,data=None,client=None):
        """Пройти настоящий multipart-маршрут игрового импорта."""
        return (client or self.user).post('/api/games/upload',files={'file':('game.w2w',data or package(),'application/zip')})

    def test_upload_card_and_permissions(self):
        """Автор меняет карточку, другой аккаунт читает; видео не затрагивается."""
        response=self.upload();self.assertEqual(response.status_code,200,response.text)
        item=response.json()['item'];gid=item['id'];self.assertTrue(item['canEdit'])
        self.assertTrue((portal.games_root()/gid/'web/index.html').exists())
        self.assertEqual(self.upload().status_code,409)
        response=self.user.post('/api/games/card',data={'game_id':gid,'title':'Новая карточка','players':2,'profile':'tv','overview':'Описание'})
        self.assertEqual(response.status_code,200,response.text)
        self.assertEqual(response.json()['item']['players'],2)
        self.admin.post('/api/auth/accounts',data={'login':'bob','password':'test-pass'})
        other=TestClient(portal.app);self.login(other,'bob','test-pass')
        self.assertEqual(other.post('/api/games/card',data={'game_id':gid,'title':'Чужая'}).status_code,403)
        self.assertEqual(other.get('/api/games').json()['items'][0]['title'],'Новая карточка')
        self.assertFalse(other.get('/api/games').json()['items'][0]['canEdit']);other.close()
        self.assertTrue(self.video.exists())

    def test_bad_archives_cleanup(self):
        """Повреждённые, опасные пути и пустые пакеты не создают проекты."""
        for content in [b'not a zip',package(bad_hash=True),package({'../escape':b'bad'}),package({'web/INDEX.html':b'duplicate'})]:
            r=self.upload(content);self.assertEqual(r.status_code,400,r.text)
        self.assertEqual(self.user.get('/api/games').json()['items'],[])
        self.assertEqual(list(portal.games_root().iterdir()),[])

    def test_symlink_and_incomplete_integrity(self):
        """Символические ссылки и неполный SHA-256 запрещены."""
        out=io.BytesIO()
        with zipfile.ZipFile(out,'w') as z:
            i=zipfile.ZipInfo('web/link');i.create_system=3;i.external_attr=(stat.S_IFLNK|0o777)<<16;z.writestr(i,'/etc/passwd')
        self.assertEqual(self.upload(out.getvalue()).status_code,400)

    def test_settings_validation_and_access(self):
        """Лимиты меняет только администратор; ручная карточка валидируется."""
        self.assertEqual(self.user.post('/api/games/settings',data={'max_upload_mb':64}).status_code,403)
        self.assertEqual(self.admin.post('/api/games/settings',data={'max_upload_mb':1}).status_code,400)
        self.assertEqual(self.admin.post('/api/games/settings',data={'max_upload_mb':64,'default_profile':'tv'}).status_code,200)
        gid=self.upload().json()['item']['id']
        self.assertEqual(self.user.get('/api/games').json()['items'][0]['profile'],'tv')
        for values in [{'players':5},{'profile':'bad'},{'poster':'javascript:alert(1)'},{'year':'abc'}]:
            r=self.user.post('/api/games/card',data=dict(game_id=gid,title='Игра',**values));self.assertEqual(r.status_code,400,r.text)

    def test_launch_isolated_origin_and_ticket(self):
        """Пропуск открывает только выбранную игру; API портала отсутствует на игровом origin."""
        gid=self.upload(package(entry='web/start.html')).json()['item']['id']
        guest=TestClient(portal.app);self.assertEqual(guest.post('/api/games/launch',data={'game_id':gid}).status_code,401);guest.close()
        response=self.user.post('/api/games/launch',data={'game_id':gid});self.assertEqual(response.status_code,200,response.text)
        url=response.json()['url'];self.assertIn(':8091/play/',url)
        game=TestClient(portal.games_app)
        self.assertEqual(game.get('/play/'+gid+'/web/start.html').status_code,401)
        response=game.get(url);self.assertEqual(response.status_code,200,response.text);self.assertIn('Game works',response.text)
        self.assertIn("connect-src 'self'",response.headers['content-security-policy'])
        self.assertEqual(game.get(url).status_code,401)
        self.assertEqual(game.get('/api/auth/me').status_code,404)
        self.assertEqual(game.get('/play/'+gid+'/manifest.json').status_code,404)
        self.assertEqual(game.get('/play/'+'0'*32+'/web/start.html').status_code,401)
        self.assertEqual(game.get('/play/'+gid+'/web/%2e%2e/manifest.json').status_code,404)
        with portal.cache_db() as con:con.execute('update games_tickets set expires=0')
        self.assertEqual(game.get('/play/'+gid+'/web/start.html').status_code,401);game.close()

    def test_https_launch_keeps_secure_origin(self):
        """HTTPS-портал выдаёт игровой HTTPS, не смешивает HTTP и защищённый контекст."""
        gid=self.upload().json()['item']['id']
        client=TestClient(portal.app,base_url='https://hub.example.ru:8090');client.headers.update(self.user.headers)
        with patch.object(portal,'games_https_state',return_value={'active':True,'url':'https://hub.example.ru:8092'}):
            response=client.post('/api/games/launch',data={'game_id':gid})
            self.assertEqual(response.status_code,200,response.text)
            self.assertTrue(response.json()['url'].startswith('https://hub.example.ru:8092/play/'))
        with patch.object(portal,'games_https_state',return_value={'active':False}):
            self.assertEqual(client.post('/api/games/launch',data={'game_id':gid}).status_code,409)
        self.assertEqual(self.user.post('/api/games/https').status_code,403);client.close()

    def test_personal_preferences_validation_and_isolation(self):
        """Настройки разделяются по аккаунтам и играм, произвольные команды запрещены."""
        gid=self.upload().json()['item']['id']
        values={'controls':'shooter','quality':'performance','opacity':0.2,'leftX':18,'leftY':80,'customLayout':True,'buttons':[{'id':'jump','label':'Прыжок','action':'Space','x':70,'y':60}]}
        response=self.user.post('/api/games/preferences',data={'game_id':gid,'preferences':json.dumps(values)})
        self.assertEqual(response.status_code,200,response.text)
        self.assertEqual(self.user.get('/api/games/preferences',params={'game_id':gid}).json()['preferences']['leftX'],18)
        self.assertEqual(self.admin.get('/api/games/preferences',params={'game_id':gid}).json()['preferences']['quality'],'balanced')
        for value in [{'opacity':0},{'fps':True},{'volume':float('nan')},{'leftX':101},{'controls':'injected'},{'buttons':[dict(values['buttons'][0],action='quit;exec evil')]},{'buttons':[values['buttons'][0]]*2}]:
            result=self.user.post('/api/games/preferences',data={'game_id':gid,'preferences':json.dumps(value)})
            self.assertEqual(result.status_code,400,result.text)

    def test_runtime_bootstrap_and_cookie_preferences(self):
        """Общий запуск добавляется без изменения игры, cookie ограничивает запись настроек."""
        gid=self.upload().json()['item']['id']
        url=self.user.post('/api/games/launch',data={'game_id':gid}).json()['url']
        client=TestClient(portal.games_app);response=client.get(url)
        self.assertEqual(response.status_code,200,response.text)
        self.assertIn('mediahub-game-boot',response.text);self.assertIn('/mediahub-runtime.js',response.text)
        self.assertEqual(client.get('/mediahub-runtime.js').status_code,200)
        cover=f'/play/{gid}/web/_mediahub/cover'
        self.assertEqual(TestClient(portal.games_app).get(cover).status_code,401)
        self.assertEqual(client.get(cover).status_code,404)
        self.user.post('/api/games/card',data={'game_id':gid,'title':'Cover','poster':'https://images.example/cover.jpg'})
        with patch.object(portal,'artwork',new=AsyncMock(return_value=HTMLResponse('image')),create=True) as image:
            self.assertEqual(client.get(cover).status_code,200);image.assert_awaited_once_with('https://images.example/cover.jpg')
        path=f'/play/{gid}/web/_mediahub/preferences'
        scope=json.loads(re.search(r'<script id="mediahub-game-boot" type="application/json">(.*?)</script>',response.text).group(1))['saveScope']
        self.assertEqual(client.post(path,json={'controls':'cursor'}).status_code,403)
        self.assertEqual(client.post(path,json={'controls':'cursor'},headers={'X-MediaHub-Game':'1','Origin':'https://foreign.example'}).status_code,403)
        response=client.post(path,json={'controls':'cursor','opacity':0.15},headers={'X-MediaHub-Game':'1','X-MediaHub-Player':scope})
        self.assertEqual(response.status_code,200,response.text)
        self.assertEqual(self.user.get('/api/games/preferences',params={'game_id':gid}).json()['preferences']['controls'],'cursor')
        other=TestClient(portal.games_app);self.assertEqual(other.post(path,json={},headers={'X-MediaHub-Game':'1'}).status_code,401);other.close();client.close()
        original=(portal.games_root()/gid/'web/index.html').read_text();self.assertNotIn('mediahub-game-boot',original)

    def test_recompiled_game_bridge_and_range(self):
        """Рекомпиляция сообщает первый кадр; игровые ресурсы читаются по Range."""
        html=b'<html><head></head><body><script>var Module={};</script><script src="game.js"></script></body></html>'
        gid=self.upload(package(adapter='recomp:maxpayne',extra={'web/index.html':html,'web/game/data.bin':b'abcdef'})).json()['item']['id']
        game=TestClient(portal.games_app)
        with patch.object(portal,'games_https_state',return_value={'active':True,'url':'https://hub.example:8092'}):
            launch=self.user.post('/api/games/launch',data={'game_id':gid}).json()
        self.assertEqual(launch['launchMode'],'window')
        page=game.get(launch['url'])
        self.assertEqual(page.status_code,200)
        self.assertIn('"detectedControls": "shooter"',page.text)
        self.assertLess(page.text.index('attachRecompiled(Module)'),page.text.index('src="game.js"'))
        part=game.get(f'https://hub.example:8092/play/{gid}/web/game/data.bin',headers={'Range':'bytes=2-4'})
        self.assertEqual(part.status_code,206)
        self.assertEqual(part.content,b'cde')
        game.close()

    def test_runtime_escapes_metadata_and_xash_adapter(self):
        """Название не может закрыть bootstrap, адаптер меняет только известный интерфейс."""
        gid=self.upload().json()['item']['id']
        self.user.post('/api/games/card',data={'game_id':gid,'title':'</script><script>alert(1)</script>'})
        url=self.user.post('/api/games/launch',data={'game_id':gid}).json()['url']
        game=TestClient(portal.games_app);html=game.get(url).text;game.close()
        self.assertNotIn('</script><script>alert(1)',html)
        self.assertIn('MediaHubGameRuntime',portal.games_xash_script('async initXash(t){return t} async onAfterLoad(t){return t}'))
        script=portal.games_xash_script('const dimensions={width:()=>window.innerWidth,height:()=>window.innerHeight}')
        self.assertIn('renderSize()[0]',script);self.assertIn('renderSize()[1]',script)
        script=portal.games_xash_script('async downloadZip(t,n,s){if(t)return await Dc(t,n,s)}')
        self.assertIn('fetchGameFile',script);self.assertNotIn('Dc(t,n,s)',script)

    def test_threaded_game_uses_https_window_from_http(self):
        """VCMI автоматически получает отдельный HTTPS-контекст даже из домашнего HTTP-хаба."""
        gid=self.upload(package(adapter='profile:heroes3')).json()['item']['id']
        with patch.object(portal,'games_https_state',return_value={'active':True,'url':'https://hub.example.ru:8092'}):
            response=self.user.post('/api/games/launch',data={'game_id':gid});self.assertEqual(response.status_code,200,response.text)
            launch=response.json();self.assertEqual(launch['launchMode'],'window');self.assertTrue(launch['url'].startswith('https://'))
            game=TestClient(portal.games_app);page=game.get(launch['url']);self.assertEqual(page.status_code,200)
            self.assertIn('SameSite=lax',page.history[0].headers['set-cookie']);self.assertIn('Secure',page.history[0].headers['set-cookie'])
            self.assertIn('"requiresWindow": true',page.text);game.close()
        with patch.object(portal,'games_https_state',return_value={'active':False}):
            self.assertEqual(self.user.post('/api/games/launch',data={'game_id':gid}).status_code,409)

    def test_vcmi_persistent_paths_include_player_scope(self):
        """OPFS-путь VCMI получает пространство игрока до инициализации worker и не меняет пакет."""
        launcher="const STORAGE='/win2web/heroes3/'+encodeURIComponent(new URL('.',location.href).pathname);"
        gid=self.upload(package(extra={'web/heroes3-launcher.js':launcher.encode()},adapter='profile:heroes3')).json()['item']['id']
        with patch.object(portal,'games_https_state',return_value={'active':True,'url':'https://hub.example:8092'}):
            game=TestClient(portal.games_app);game.get(self.user.post('/api/games/launch',data={'game_id':gid}).json()['url'])
            response=game.get(f'https://hub.example:8092/play/{gid}/web/heroes3-launcher.js')
            self.assertEqual(response.status_code,200,response.text);self.assertIn('MediaHubGameRuntime.saveScope',response.text)
            self.assertEqual((portal.games_root()/gid/'web/heroes3-launcher.js').read_text(),launcher);game.close()

    def test_player_namespace_and_stale_account_guard(self):
        """Один и тот же проект получает разные хранилища игроков, старая вкладка не пишет чужие настройки."""
        gid=self.upload().json()['item']['id']
        def launch(client):
            page=client.get(self.user.post('/api/games/launch',data={'game_id':gid}).json()['url'])
            return json.loads(re.search(r'<script id="mediahub-game-boot" type="application/json">(.*?)</script>',page.text).group(1))
        first=TestClient(portal.games_app);one=launch(first)
        second=TestClient(portal.games_app)
        page=second.get(self.admin.post('/api/games/launch',data={'game_id':gid}).json()['url'])
        two=json.loads(re.search(r'<script id="mediahub-game-boot" type="application/json">(.*?)</script>',page.text).group(1))
        self.assertNotEqual(one['saveScope'],two['saveScope']);self.assertEqual(one['saveScope'],launch(first)['saveScope'])
        path=f'/play/{gid}/web/_mediahub/preferences'
        stale=second.post(path,json={'leftSensitivity':2},headers={'X-MediaHub-Game':'1','X-MediaHub-Player':one['saveScope']})
        self.assertEqual(stale.status_code,409)
        result=second.post(path,json={'leftSensitivity':0.4,'rightSensitivity':2.5,'touchpadSensitivity':1.5},headers={'X-MediaHub-Game':'1','X-MediaHub-Player':two['saveScope']})
        self.assertEqual(result.status_code,200,result.text)
        self.assertEqual(self.admin.get('/api/games/preferences',params={'game_id':gid}).json()['preferences']['rightSensitivity'],2.5)
        self.assertEqual(self.user.get('/api/games/preferences',params={'game_id':gid}).json()['preferences']['rightSensitivity'],1)
        for key in ('leftSensitivity','rightSensitivity','touchpadSensitivity'):
            self.assertEqual(self.user.post('/api/games/preferences',data={'game_id':gid,'preferences':json.dumps({key:float('nan')})}).status_code,400)
        legacy=portal.games_validate_preferences({'sensitivity':1.7})
        self.assertEqual([legacy[key] for key in ('leftSensitivity','rightSensitivity','touchpadSensitivity')],[1.7]*3)
        first.close();second.close()

    def test_resource_parts_require_cookie_and_bound_memory(self):
        """Докачка защищена игровым пропуском, выдаёт не более 2 МиБ и отклоняет обход пути."""
        gid=self.upload().json()['item']['id']
        data=b'a'*(2*1024**2)+b'end'
        (portal.games_root()/gid/'web/big.bin').write_bytes(data)
        url=self.user.post('/api/games/launch',data={'game_id':gid}).json()['url']
        route=f'/play/{gid}/web/_mediahub/resource'
        other=TestClient(portal.games_app);self.assertEqual(other.get(route,params={'path':'web/big.bin'}).status_code,401);other.close()
        game=TestClient(portal.games_app);game.get(url)
        info=game.get(route,params={'path':'web/big.bin'});self.assertEqual(info.status_code,200,info.text)
        self.assertEqual(info.json()['size'],len(data));self.assertEqual(info.json()['chunkSize'],2*1024**2)
        first=game.get(route,params={'path':'web/big.bin','offset':0});self.assertEqual(len(first.content),2*1024**2)
        self.assertEqual(first.headers['x-mediahub-part-sha256'],hashlib.sha256(data[:-3]).hexdigest())
        self.assertEqual(game.get(route,params={'path':'web/big.bin','offset':2*1024**2}).content,b'end')
        for offset in (1,len(data),2**40):self.assertEqual(game.get(route,params={'path':'web/big.bin','offset':offset}).status_code,416)
        for path in ('../manifest.json','web/../manifest.json','manifest.json','web/_mediahub/cover'):
            self.assertEqual(game.get(route,params={'path':path}).status_code,404)
        game.close()

    def test_cookie_csrf_and_filename(self):
        """Загрузка требует сессию и защитный заголовок браузера."""
        client=TestClient(portal.app);self.login(client,'admin','admin');del client.headers['Authorization']
        self.assertEqual(self.upload(client=client).status_code,403)
        client.headers['X-MediaHub-Auth']='1';self.assertEqual(self.upload(client=client).status_code,200)
        self.assertEqual(client.post('/api/games/upload',files={'file':('test.exe',b'bad')}).status_code,400);client.close()


    def test_replace_and_delete_game_permissions_and_preservation(self):
        """Замена сохраняет карточку и настройки, плохой архив — старые файлы; удаление отзывает пропуски."""
        gid=self.upload().json()['item']['id']
        self.user.post('/api/games/card',data={'game_id':gid,'title':'Моя игра','overview':'Личное описание'})
        settings={'controls':'pc','leftEnabled':False,'rightEnabled':True,'touchpadEnabled':True,'touchpadX':35,'touchpadY':61,'movementSpeed':1.37,'leftDeadzone':0.07,'rightCurve':1.42}
        self.assertEqual(self.user.post('/api/games/preferences',data={'game_id':gid,'preferences':json.dumps(settings)}).status_code,200)
        url=self.user.post('/api/games/launch',data={'game_id':gid}).json()['url']
        game=TestClient(portal.games_app);self.assertEqual(game.get(url).status_code,200)
        old=(portal.games_root()/gid/'web/index.html').read_bytes()
        def replace(data,client=None):
            return (client or self.user).post('/api/games/upload',data={'game_id':gid},files={'file':('new.w2w',data)})
        self.admin.post('/api/auth/accounts',data={'login':'bob','password':'test-pass'})
        other=TestClient(portal.app);self.login(other,'bob','test-pass')
        self.assertEqual(replace(package(),other).status_code,403)
        self.assertEqual(other.post('/api/games/delete',data={'game_id':gid}).status_code,403)
        other.close()
        self.assertEqual(replace(package(bad_hash=True)).status_code,400)
        self.assertEqual((portal.games_root()/gid/'web/index.html').read_bytes(),old)
        changed=package({'web/index.html':b'<html>New game</html>'})
        result=replace(changed);self.assertEqual(result.status_code,200,result.text)
        self.assertEqual(result.json()['item']['id'],gid)
        self.assertEqual(result.json()['item']['title'],'Моя игра')
        self.assertEqual(result.json()['item']['overview'],'Личное описание')
        self.assertEqual((portal.games_root()/gid/'web/index.html').read_bytes(),b'<html>New game</html>')
        saved=self.user.get('/api/games/preferences',params={'game_id':gid}).json()['preferences']
        for key,value in settings.items():self.assertEqual(saved[key],value)
        self.assertEqual(game.get(f'/play/{gid}/web/index.html').status_code,401)
        self.assertEqual(len(self.user.get('/api/games').json()['items']),1)
        # Повтор того же файла в существующую карточку разрешён.
        self.assertEqual(replace(changed).status_code,200)
        self.assertEqual(self.admin.post('/api/games/delete',data={'game_id':gid}).status_code,200)
        self.assertFalse((portal.games_root()/gid).exists());self.assertTrue(self.video.exists())
        self.assertEqual(self.user.get('/api/games').json()['items'],[])
        with portal.cache_db() as con:
            for table in ('account_game_preferences','games_tickets'):
                self.assertEqual(con.execute('select count(*) from '+table+' where game_id=?',(gid,)).fetchone()[0],0)
        self.assertEqual(list(portal.games_root().iterdir()),[]);game.close()

    def test_new_control_preferences_limits(self):
        """Точные настройки отклоняют NaN, бесконечность, неверные типы и выход за пределы."""
        for key,bad in [('leftEnabled',1),('invertLookY','yes'),('leftDeadzone',0.6),('rightCurve',0),('movementSpeed',4),('touchpadX',98),('moveThreshold',0),('leftScale',3)]:
            with self.subTest(key=key):
                with self.assertRaises(portal.HTTPException):portal.games_validate_preferences({key:bad})
        for number in (float('nan'),float('inf'),-float('inf')):
            with self.assertRaises(portal.HTTPException):portal.games_validate_preferences({'movementSpeed':number})

    def test_shared_game_controls_for_all_players(self):
        """Автор сохраняет раскладку игры для всех; личные изменения поверх; чужой аккаунт не может."""
        gid=self.upload().json()['item']['id']
        def game_client(client):
            game=TestClient(portal.games_app);page=game.get(client.post('/api/games/launch',data={'game_id':gid}).json()['url'])
            boot=json.loads(re.search(r'<script id="mediahub-game-boot" type="application/json">(.*?)</script>',page.text).group(1));return game,boot
        owner,boot=game_client(self.user);self.assertTrue(boot['canShareControls'])
        pad=['']*16;pad[1]='KeyC'
        path=f'/play/{gid}/web/_mediahub/controls'
        self.assertEqual(owner.post(path,json={'padMap':pad}).status_code,403)
        response=owner.post(path,json={'roleKeys':{'crouch':'KeyC'},'padMap':pad,'rightStick':'arrows','opacity':0.9},headers={'X-MediaHub-Game':'1'})
        self.assertEqual(response.status_code,200,response.text);self.assertNotIn('opacity',response.json()['controls'])
        shared=self.admin.get('/api/games/preferences',params={'game_id':gid}).json()['preferences']
        self.assertEqual((shared['roleKeys'],shared['padMap'][1],shared['rightStick']),({'crouch':'KeyC'},'KeyC','arrows'))
        self.admin.post('/api/games/preferences',data={'game_id':gid,'preferences':json.dumps({'roleKeys':{'jump':'KeyJ'}})})
        mine=self.admin.get('/api/games/preferences',params={'game_id':gid}).json()['preferences']
        self.assertEqual(mine['roleKeys'],{'crouch':'KeyC','jump':'KeyJ'})
        self.user.post('/api/games/card',data={'game_id':gid,'title':'Карточка'})
        self.assertEqual(self.admin.get('/api/games/preferences',params={'game_id':gid}).json()['preferences']['padMap'][1],'KeyC','Card edit keeps shared controls')
        self.admin.post('/api/auth/accounts',data={'login':'bob','password':'test-pass'})
        other=TestClient(portal.app);self.login(other,'bob','test-pass');stranger,boot=game_client(other);self.assertFalse(boot['canShareControls'])
        self.assertEqual(stranger.post(path,json={'padMap':pad},headers={'X-MediaHub-Game':'1'}).status_code,403)
        for client in (owner,stranger,other):client.close()
        with self.assertRaises(portal.HTTPException):portal.games_validate_preferences({'roleKeys':{'hack':'KeyC'}})

    def test_gamepad_remap_preferences(self):
        """Раскладка геймпада: ровно 16 кнопок, только допустимые действия или пусто."""
        pad=['']*16;pad[1]='KeyC';pad[7]='mouse:0'
        checked=portal.games_validate_preferences({'padMap':pad,'moveKeys':'arrows'})
        self.assertEqual((checked['padMap'][1],checked['moveKeys']),('KeyC','arrows'))
        for bad in [['KeyC']*15,['rm -rf']+['']*15,[1]+['']*15,'KeyC']:
            with self.assertRaises(portal.HTTPException):portal.games_validate_preferences({'padMap':bad})
        mouse=['']*16;mouse[4]='wheel:up';mouse[0]='mouse:0'
        checked=portal.games_validate_preferences({'mouseMap':mouse,'padMouse':True})
        self.assertEqual((checked['mouseMap'][4],checked['padMouse']),('wheel:up',True))
        for bad in [{'mouseMap':['wheel:left']+['']*15},{'padMouse':'yes'}]:
            with self.assertRaises(portal.HTTPException):portal.games_validate_preferences(bad)

    def test_screen_fit_and_keyboard_preferences(self):
        """Заполнение экрана, авто-полный экран и клавиша консоли проходят проверку, мусор — нет."""
        checked=portal.games_validate_preferences({'fit':'fill','autoFullscreen':False,'buttons':[{'id':'c','label':'~','action':'Backquote','x':50,'y':50}]})
        self.assertEqual((checked['fit'],checked['autoFullscreen'],checked['buttons'][0]['action']),('fill',False,'Backquote'))
        self.assertEqual(portal.games_validate_preferences({})['fit'],'auto')
        self.assertEqual(portal.games_validate_preferences({'fit':'cover'})['fit'],'cover')
        for key,bad in [('fit','stretch'),('autoFullscreen','yes')]:
            with self.assertRaises(portal.HTTPException):portal.games_validate_preferences({key:bad})

    def test_replace_rolls_back_files_if_database_write_fails(self):
        """Сбой БД после распаковки возвращает старые файлы и освобождает установщик."""
        gid=self.upload().json()['item']['id'];original=portal.cache_db
        class BrokenConnection:
            def __init__(self):self.context=original()
            def __enter__(self):self.con=self.context.__enter__();return self
            def __exit__(self,*args):return self.context.__exit__(*args)
            def execute(self,query,args=()):
                if query.startswith('update games_projects set manifest='):raise OSError('disk failure')
                return self.con.execute(query,args)
        with patch.object(portal,'cache_db',BrokenConnection):
            result=self.user.post('/api/games/upload',data={'game_id':gid},files={'file':('new.w2w',package({'web/index.html':b'new'}))})
        self.assertEqual(result.status_code,507,result.text)
        self.assertIn(b'Game works',(portal.games_root()/gid/'web/index.html').read_bytes())
        self.assertEqual([x.name for x in portal.games_root().iterdir()],[gid])
        self.assertFalse(portal.GAMES_IMPORT_LOCK.locked())


    def test_touch_racing_and_gamepad_preferences_roundtrip(self):
        """Режимы элементов и четыре отдельные раскладки проходят личное API без потери данных."""
        gid=self.upload().json()['item']['id']
        values={'controls':'racing','inputDevice':'gamepad','leftMode':'buttons','rightMode':'area','racingKeys':'wasd','leftRadius':85,'lookSpeed':420,'lookJitter':0.45,'lookFilter':0.2,'lookMaxStep':35,'gamepadDeadzone':0.21,'gamepadSensitivity':0.9,'layouts':{'shooter':{'customLayout':True,'buttons':[{'id':'fire','label':'Огонь','action':'mouse:0','x':82,'y':55}],'leftMode':'panel','rightMode':'touchpad'},'racing':{'customLayout':False,'buttons':[],'leftMode':'buttons'}}}
        response=self.user.post('/api/games/preferences',data={'game_id':gid,'preferences':json.dumps(values)});self.assertEqual(response.status_code,200,response.text)
        saved=self.user.get('/api/games/preferences',params={'game_id':gid}).json()['preferences']
        for key,value in values.items():self.assertEqual(saved[key],value)
        for values in ({'leftMode':'bad'},{'rightMode':'bad'},{'lookFilter':1},{'gamepadDeadzone':float('nan')},{'lookMaxStep':0},{'layouts':{'shooter':{'layouts':{}}}},{'layouts':{'bad':{}}}):
            with self.assertRaises(portal.HTTPException):portal.games_validate_preferences(values)

    def test_physical_gamepad_uses_secure_top_level_launch(self):
        """Физический геймпад получает отдельный HTTPS-контекст даже из HTTP-хаба."""
        gid=self.upload().json()['item']['id']
        self.user.post('/api/games/preferences',data={'game_id':gid,'preferences':json.dumps({'inputDevice':'gamepad'})})
        with patch.object(portal,'games_https_state',return_value={'active':True,'url':'https://hub.example.ru:8092'}):
            launch=self.user.post('/api/games/launch',data={'game_id':gid}).json();self.assertEqual(launch['launchMode'],'window');self.assertTrue(launch['url'].startswith('https://'))
            game=TestClient(portal.games_app);page=game.get(launch['url']);self.assertEqual(page.status_code,200,page.text)
            self.assertIn('SameSite=lax',page.history[0].headers['set-cookie']);self.assertIn('Secure',page.history[0].headers['set-cookie']);game.close()
        with patch.object(portal,'games_https_state',return_value={'active':False}):self.assertEqual(self.user.post('/api/games/launch',data={'game_id':gid}).status_code,409)


    def test_blank_custom_layout_and_hundred_buttons(self):
        """Пустая схема не требует шаблона; лимит своих кнопок одинаков в основной и сохранённой схеме."""
        blank=portal.games_validate_preferences({'controls':'custom','customLayout':True,'buttons':[]})
        self.assertEqual(blank['buttons'],[])
        buttons=[{'id':'b'+str(i),'label':'Кнопка '+str(i),'action':'Space','x':50,'y':50} for i in range(100)]
        checked=portal.games_validate_preferences({'controls':'custom','customLayout':True,'buttons':buttons,'layouts':{'custom':{'buttons':buttons,'customLayout':True}}})
        self.assertEqual(len(checked['buttons']),100);self.assertEqual(len(checked['layouts']['custom']['buttons']),100)
        too_many=buttons+[dict(buttons[0],id='extra')]
        for value in ({'buttons':too_many},{'layouts':{'custom':{'buttons':too_many}}}):
            with self.assertRaises(portal.HTTPException):portal.games_validate_preferences(value)


    def test_game_window_requirements_do_not_imply_threads(self):
        """Рекомпиляция и физический геймпад не требуют SharedArrayBuffer без явных потоков."""
        self.assertFalse(portal.games_capabilities({'adapter_id':'recomp:maxpayne'})['threads'])
        self.assertTrue(portal.games_capabilities({'adapter_id':'recomp:maxpayne'})['secure'])
        self.assertTrue(portal.games_capabilities({'adapter_id':'profile:heroes3'})['threads'])
        self.assertTrue(portal.games_capabilities({'browser':{'requires':['threads']}})['threads'])
        self.assertFalse(portal.games_capabilities({'browser':{'requires':['audio_worklet']}})['threads'])

    def test_tv_room_launch_controller_and_websocket_release(self):
        """Настоящий канал связывает только свою комнату, передаёт ввод и отпускает при обрыве."""
        def event(peer):
            """Служебный heartbeat не меняет порядок игровых событий."""
            while True:
                value=peer.receive_json()
                if value.get('type')!='ping':return value
        gid=self.upload().json()['item']['id'];device='tv-game-test'
        self.user.get('/api/remote/poll',params={'device':device,'name':'Тестовый ТВ','kind':'tv','games':1,'wait':0})
        with patch.object(portal,'games_https_state',return_value={'active':True,'url':'https://games.example'}):
            result=self.user.post('/api/games/tv',data={'game_id':gid,'device':device});self.assertEqual(result.status_code,200,result.text);room=result.json()['room']
            commands=self.user.get('/api/remote/poll',params={'device':device,'kind':'tv','games':1,'wait':0}).json()['commands'];self.assertEqual(commands[-1]['action'],'game');self.assertEqual(commands[-1]['room'],room)
            receiver=self.user.post('/api/games/launch',data={'game_id':gid,'device':device,'room_id':room}).json();self.assertEqual(receiver['room'],room)
            with TestClient(portal.games_app,base_url='https://games.example') as game:
                controller=game.get(result.json()['url']);self.assertEqual(controller.status_code,200,controller.text);self.assertIn('"controller": true',controller.text);self.assertNotIn('src="game.js"',controller.text)
                page=game.get(receiver['url']);self.assertEqual(page.status_code,200,page.text);self.assertIn('"role": "receiver"',page.text)
                cookie='mh_game_'+gid+'='+game.cookies.get('mh_game_'+gid);headers={'origin':'https://games.example','cookie':cookie};route=f'wss://games.example/play/{gid}/web/_mediahub/control/{room}/socket'
                with game.websocket_connect(route+'?role=receiver',headers=headers) as tv:
                    self.assertEqual(event(tv)['type'],'hello');self.assertFalse(event(tv)['connected'])
                    with game.websocket_connect(route+'?role=controller',headers=headers) as phone:
                        event(phone);self.assertTrue(event(phone)['connected']);self.assertTrue(event(tv)['connected'])
                        phone.send_json({'type':'input','seq':1,'actions':['KeyW','Space'],'axes':[0,-1,.5,0],'look':[3,4],'lookActive':True});state=event(tv);self.assertEqual(state['actions'],['KeyW','Space']);self.assertEqual(state['look'],[3,4])
                        phone.send_json({'type':'input','seq':2,'actions':['KeyW'],'sentAt':0});self.assertEqual(event(tv)['type'],'release')
                        phone.send_json({'type':'config','preferences':{'controls':'racing','leftMode':'buttons'}});self.assertEqual(event(tv)['preferences']['controls'],'racing')
                    self.assertEqual(event(tv)['type'],'release');self.assertFalse(event(tv)['connected'])
                with self.assertRaises(WebSocketDisconnect):
                    with game.websocket_connect(route+'?role=controller',headers=dict(headers,origin='https://evil.example')):pass
            other=self.admin.post('/api/games/tv',data={'game_id':gid,'room_id':room});self.assertEqual(other.status_code,404)
            self.assertEqual(len(self.user.get('/api/games').json()['sessions']),1)

    def test_tv_room_requires_updated_device_and_valid_input(self):
        """Старое приложение не принимает запуск; произвольные команды/NaN не проходят канал."""
        gid=self.upload().json()['item']['id'];device='old-tv-test'
        self.user.get('/api/remote/poll',params={'device':device,'kind':'tv','wait':0})
        result=self.user.post('/api/games/tv',data={'game_id':gid,'device':device});self.assertEqual(result.status_code,409,result.text)
        for value in ({'seq':1,'actions':['quit;exec bad']},{'seq':1,'axes':[0,float('nan'),0,0]},{'seq':True},{'seq':1,'look':[1000,0]}):
            with self.assertRaises(ValueError):portal.games_validate_control(value)
        self.assertEqual(portal.games_validate_control({'seq':1,'actions':['Space','Space']})['actions'],['Space'])


if __name__=='__main__':unittest.main()
