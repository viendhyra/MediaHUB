"""HTTPS: проверка домена, заголовков прокси и возврата конфигурации после ошибки ACME."""
import ast
import hashlib
import json
import re
import shutil
import sqlite3
import subprocess
import tempfile
import time
import types
import unittest
from pathlib import Path
from datetime import datetime
from unittest.mock import patch


class HttpsTests(unittest.TestCase):
    def setUp(self):
        tree=ast.parse((Path(__file__).parents[1]/'system_setup.py').read_text(encoding='utf-8'))
        nodes=[n for n in tree.body if isinstance(n,ast.FunctionDef) and n.name in {'https_domain','https_nginx_config','https_job','https_nextcloud_certificate'}]
        self.scope={'re':re,'time':time,'Path':Path,'json':json,'sqlite3':sqlite3,'subprocess':subprocess,'fcntl':types.SimpleNamespace(flock=lambda *a:None,LOCK_EX=1,LOCK_NB=2)}
        exec(compile(ast.Module(body=nodes,type_ignores=[]),'system_setup.py','exec'),self.scope)

    def test_domain_and_streaming_config(self):
        normalize=self.scope['https_domain']
        self.assertEqual(normalize('https://HUB.example.ru/'),'hub.example.ru')
        for bad in ['example.ru;id','a.ru/path','a.ru:443','127.0.0.1','*.example.ru','a..ru','-bad.ru','a.ru\nlisten 22']:
            with self.assertRaises(ValueError,msg=bad):normalize(bad)
        config=self.scope['https_nginx_config']('hub.example.ru',8090,True)
        self.assertIn('location = /api/workspace/upload {\n        client_max_body_size 2049m;',config)
        for value in ['listen 443 ssl','TLSv1.2 TLSv1.3','X-Forwarded-Proto $scheme','X-Forwarded-For $remote_addr','proxy_buffering off','proxy_read_timeout 3600s','/.well-known/acme-challenge/','return 301 https://hub.example.ru$request_uri']:
            self.assertIn(value,config)
        self.assertNotIn('$proxy_add_x_forwarded_for',config)
        custom=self.scope['https_nginx_config']('example.ru',8090,True,8443,8090)
        self.assertIn('listen 8443 ssl',custom);self.assertIn('return 301 https://example.ru:8090$request_uri',custom)

    def test_nextcloud_keeps_site_and_rolls_back_on_certificate_failure(self):
        original='server {\n    listen 80;\n    root /var/www/nextcloud;\n    location ^~ /.well-known { return 301 /index.php$request_uri; }\n}\n'
        state={'config':original,'fail':False,'copied':False}
        def command(args,timeout):
            self.assertEqual(args[:4],['pct','exec','100','--']);cmd=args[4:]
            if cmd[0]=='cat':return subprocess.CompletedProcess(args,0,state['config'],'')
            if cmd[0]=='python3' and len(cmd)==4:state['config']=cmd[3]
            if cmd[0]=='certbot' and state['fail']:raise RuntimeError('ACME unavailable')
            if cmd[0]=='cp' and cmd[2].endswith('.bak'):state['config']=original
            return subprocess.CompletedProcess(args,0,'','')
        self.scope['https_copy_nextcloud_certificate']=lambda *a:state.update(copied=True)
        self.scope['https_nextcloud_certificate']('example.ru',100,command)
        self.assertIn('root /var/www/nextcloud;',state['config']);self.assertIn('listen 80;',state['config']);self.assertIn('listen 443 ssl;',state['config']);self.assertIn('location ^~ /.well-known/acme-challenge/',state['config']);self.assertTrue(state['copied'])
        state.update(config=original,fail=True,copied=False)
        with self.assertRaisesRegex(RuntimeError,'ACME unavailable'):self.scope['https_nextcloud_certificate']('example.ru',100,command)
        self.assertEqual(state['config'],original);self.assertFalse(state['copied'])

    def test_acme_failure_rolls_back_existing_https(self):
        with tempfile.TemporaryDirectory() as temporary:
            root=Path(temporary);state=root/'state';state.mkdir();conf=root/'etc/nginx/sites-available/mediahub-https';conf.parent.mkdir(parents=True)
            conf.write_text('previous working config');link=root/'etc/nginx/sites-enabled/mediahub-https';link.parent.mkdir(parents=True)
            db=root/'db';salt='test';hashed=hashlib.pbkdf2_hmac('sha256',b'changed',salt.encode(),200000).hex()
            with sqlite3.connect(db) as con:
                con.execute('create table accounts(login,password_hash)');con.execute('insert into accounts values(?,?)',('admin',salt+':'+hashed))
            con.close()
            (state/'https.json').write_text(json.dumps({'active':True,'domain':'old.example.ru','url':'https://old.example.ru'}))
            calls=[]
            def command(args,**kwargs):
                calls.append(args)
                if args[0]=='curl':
                    challenge=root/'var/lib/mediahub/acme/.well-known/acme-challenge'
                    return subprocess.CompletedProcess(args,0,next(challenge.iterdir()).read_text(),'')
                if args[0]=='certbot':return subprocess.CompletedProcess(args,1,'','ACME unavailable')
                return subprocess.CompletedProcess(args,0,'','')
            self.scope.update(Path=lambda p:root/str(p).lstrip('/') if str(p).startswith(('/etc/','/var/')) else Path(p),STATE_DIR=state,LOCK_FILE=state/'lock',ensure_state_dir=lambda:None,write_state=lambda **kw:None,read_env_file=lambda:{'MEDIAHUB_CACHE_DB':str(db)},subprocess=types.SimpleNamespace(run=command))
            with patch.object(Path,'symlink_to'):
                self.assertEqual(self.scope['https_job']('new.example.ru'),1)
            self.assertEqual(conf.read_text(),'previous working config')
            result=json.loads((state/'https.json').read_text())
            self.assertTrue(result['active']);self.assertFalse(result['running']);self.assertEqual(result['domain'],'old.example.ru')
            self.assertIn('ACME unavailable',result['message'])
            self.assertFalse(list((root/'var/lib/mediahub/acme/.well-known/acme-challenge').iterdir()))


class WorkspaceHttpsUpgradeTests(unittest.TestCase):
    def test_existing_https_upgrade_and_rollback(self):
        """Обычное обновление дополняет сайт один раз и возвращает его при ошибке nginx."""
        tree=ast.parse((Path(__file__).parents[1]/'system_setup.py').read_text(encoding='utf-8'))
        nodes=[n for n in tree.body if isinstance(n,ast.FunctionDef) and n.name=='workspace_configure_https']
        with tempfile.TemporaryDirectory() as temporary:
            root=Path(temporary);state=root/'state';state.mkdir()
            (state/'https.json').write_text(json.dumps({'active':True}))
            main=root/'etc/nginx/sites-available/mediahub-https';main.parent.mkdir(parents=True)
            original='server {\n    client_max_body_size 32m;\n    location / { proxy_pass http://127.0.0.1:8090; }\n}\n'
            main.write_text(original)
            calls=[];fail=[False]
            def run(args,**kwargs):
                calls.append(args)
                return subprocess.CompletedProcess(args,1 if fail[0] and args==['nginx','-t'] else 0,'','invalid config' if fail[0] else '')
            scope={'Path':lambda value:root/str(value).lstrip('/') if str(value).startswith('/etc/') else Path(value),
                   'STATE_DIR':state,'_load_json':lambda path,default:json.loads(path.read_text()),
                   'read_env_file':lambda:{'MEDIAHUB_PORT':'8090'},'datetime':datetime,'shutil':shutil,
                   'subprocess':types.SimpleNamespace(run=run)}
            exec(compile(ast.Module(body=nodes,type_ignores=[]),'system_setup.py','exec'),scope)
            upgrade=scope['workspace_configure_https']
            self.assertTrue(upgrade()['active'])
            self.assertIn('location = /api/workspace/upload',main.read_text())
            self.assertEqual(main.read_text().count('location = /api/workspace/upload'),1)
            self.assertTrue(upgrade()['active'])
            self.assertEqual(calls.count(['nginx','-t']),1)
            main.write_text(original);fail[0]=True
            with self.assertRaisesRegex(RuntimeError,'invalid config'):upgrade()
            self.assertEqual(main.read_text(),original)
            self.assertTrue(list(main.parent.glob('mediahub-https.workspace-*.bak')))


if __name__=='__main__':unittest.main()

class GameHttpsTests(unittest.TestCase):
    def test_configuration_and_upload_limit(self):
        """Игры используют другой TLS-origin; большой upload разрешён только своему маршруту."""
        tree=ast.parse((Path(__file__).parents[1]/'system_setup.py').read_text(encoding='utf-8'))
        nodes=[n for n in tree.body if isinstance(n,ast.FunctionDef) and n.name in {'https_domain','https_nginx_config','games_https_nginx_config'}]
        scope={'re':re};exec(compile(ast.Module(body=nodes,type_ignores=[]),'system_setup.py','exec'),scope)
        config=scope['games_https_nginx_config']('hub.example.ru',8091,8092)
        for value in ['listen 8092 ssl','proxy_pass http://127.0.0.1:8091','/live/hub.example.ru/fullchain.pem','access_log off','TLSv1.2 TLSv1.3']:
            self.assertIn(value,config)
        self.assertNotIn('proxy_pass http://127.0.0.1:8090',config)
        for bad in [80,8091,65536]:
            with self.assertRaises(ValueError):scope['games_https_nginx_config']('hub.example.ru',8091,bad)
        portal=scope['https_nginx_config']('hub.example.ru',8090,True)
        self.assertIn('location = /api/games/upload {\n        client_max_body_size 4097m;',portal)
        self.assertIn('client_max_body_size 32m;',portal)

    def test_existing_certificate_and_rollback(self):
        """Настройка использует имеющийся сертификат и возвращает рабочий nginx после ошибки."""
        tree=ast.parse((Path(__file__).parents[1]/'system_setup.py').read_text(encoding='utf-8'))
        nodes=[n for n in tree.body if isinstance(n,ast.FunctionDef) and n.name in {'https_domain','games_https_nginx_config','games_configure_https'}]
        with tempfile.TemporaryDirectory() as temporary:
            root=Path(temporary);state=root/'state';state.mkdir()
            (state/'https.json').write_text(json.dumps({'active':True,'domain':'hub.example.ru','listenPort':8443}))
            main=root/'etc/nginx/sites-available/mediahub-https';main.parent.mkdir(parents=True)
            main.write_text('server {\n    location / { proxy_pass http://127.0.0.1:8090; }\n}\n')
            games=main.with_name('mediahub-games');games.write_text('previous game config')
            link=root/'etc/nginx/sites-enabled/mediahub-games';link.parent.mkdir(parents=True);link.write_text('existing link')
            cert=root/'etc/letsencrypt/live/hub.example.ru';cert.mkdir(parents=True)
            for filename in ['fullchain.pem','privkey.pem']:(cert/filename).write_text('test certificate')
            commands=[];fail=[False]
            def run(args,**kwargs):
                commands.append(args)
                return subprocess.CompletedProcess(args,1 if fail[0] and args==['nginx','-t'] else 0,'','invalid test config' if fail[0] else '')
            def mapped(value):
                return root/str(value).lstrip('/') if str(value).startswith('/etc/') else Path(value)
            scope={'Path':mapped,'STATE_DIR':state,'json':json,'re':re,'read_env_file':lambda:{},'subprocess':types.SimpleNamespace(run=run)}
            exec(compile(ast.Module(body=nodes,type_ignores=[]),'system_setup.py','exec'),scope)
            result=scope['games_configure_https']();self.assertTrue(result['active']);self.assertEqual(result['url'],'https://hub.example.ru:8092')
            self.assertIn('location = /api/games/upload',main.read_text())
            self.assertIn('location = /api/workspace/upload',main.read_text())
            previous_main=main.read_text();previous_games=games.read_text();fail[0]=True
            with self.assertRaises(RuntimeError):scope['games_configure_https']()
            self.assertEqual(main.read_text(),previous_main);self.assertEqual(games.read_text(),previous_games)
            self.assertEqual(json.loads((state/'games-https.json').read_text())['url'],result['url'])
