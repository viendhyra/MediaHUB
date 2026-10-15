"""HTTPS: проверка домена, заголовков прокси и возврата конфигурации после ошибки ACME."""
import ast
import hashlib
import json
import re
import sqlite3
import subprocess
import tempfile
import time
import types
import unittest
from pathlib import Path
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


if __name__=='__main__':unittest.main()
