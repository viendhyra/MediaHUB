"""Личный ChatGPT для домашней VM. Вход только через loopback в SSH-туннеле."""
import base64, hashlib, json, os, secrets, sys, tempfile, time, uuid
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlencode, urlsplit
import httpx

ROOT=Path('/var/lib/mediahub-siwc')
ISSUER='https://auth.openai.com'
BASE=ISSUER+'/api/accounts'
API='https://api.openai.com/v1'
SCOPE='chatgpt.tokens.use.direct'
DYNAMIC='dynamic_agent_client'
REDIRECT='http://127.0.0.1:1455/auth/callback'


@contextmanager
def locked():
    """Один владелец обновления сессии даже при разных процессах."""
    import fcntl
    ROOT.mkdir(mode=0o700,parents=True,exist_ok=True)
    if ROOT.is_symlink() or ROOT.stat().st_uid!=os.geteuid() or ROOT.stat().st_mode&0o077:raise PermissionError()
    with (ROOT/'lock').open('a') as f:
        fcntl.flock(f,fcntl.LOCK_EX)
        yield


def write(name,obj):
    """Атомарная запись, права 0600."""
    with tempfile.NamedTemporaryFile(mode='w',dir=ROOT,delete=False) as f:
        json.dump(obj,f)
        f.flush();os.fsync(f.fileno())
    Path(f.name).replace(ROOT/name)


def read(name):
    """Настройки не попадают в базу хаба и архивы медиатеки."""
    try:return json.loads((ROOT/name).read_text())
    except FileNotFoundError:return {}


def checked_endpoint(c,field):
    """Не передавать реквизиты постороннему узлу."""
    meta=c.get(ISSUER+'/.well-known/openid-configuration').raise_for_status().json()
    url=meta[field]
    if meta['issuer'].rstrip('/')!=ISSUER or not url.startswith(ISSUER+'/'):raise ValueError()
    return url


def validate(c,data,cid,nonce,old):
    """Проверить подпись, получателя, срок и привязку учётной записи."""
    import jwt
    token=data['id_token']
    keys=jwt.PyJWKSet.from_dict(c.get(checked_endpoint(c,'jwks_uri')).raise_for_status().json())
    key=keys[jwt.get_unverified_header(token)['kid']]
    claims=jwt.decode(token,key.key,algorithms=['RS256'],issuer=ISSUER,audience=cid,
        options={'require':['exp','sub','aud','iss','nonce']})
    if claims['nonce']!=nonce or not claims['sub'] or old.get('subject',claims['sub'])!=claims['sub']:raise ValueError()
    return claims['sub']


def credentials(data,old):
    """Не считать вход разрешением на расход подписки."""
    scope=data.get('scope',old.get('scope',''))
    if SCOPE not in scope.split() or not data.get('access_token') or data.get('token_type','Bearer').lower()!='bearer':
        raise ValueError('scope')
    return dict(old,access_token=data['access_token'],refresh_token=data.get('refresh_token') or old.get('refresh_token'),
                id_token=data.get('id_token') or old.get('id_token'),scope=scope,expires=time.time()+int(data['expires_in']))


def session(uid):
    """Обновлять только сеанс привязанного администратора."""
    with locked():
        profile=read('profile')
        if profile.get('uid')!=uid or not profile.get('access_token'):raise PermissionError()
        if profile['expires']<=time.time()+90:
            if not profile.get('refresh_token'):raise PermissionError()
            with httpx.Client(timeout=12,trust_env=False) as c:
                resp=c.post(BASE+'/oauth/token',data=dict(grant_type='refresh_token',client_id=profile['client_id'],
                    refresh_token=profile['refresh_token'],resource=API))
                if resp.status_code in (400,401):raise PermissionError()
                profile=credentials(resp.raise_for_status().json(),profile)
                write('profile',profile)
        return profile['access_token']


def login(uid):
    """Вход в системном браузере через локальную переадресацию SSH."""
    with locked():
        host=read('host') or {'id':uuid.uuid4().urn}
        write('host',host)
        old=read('profile')
        if old and old['uid']!=uid:raise PermissionError()
    state,nonce,verifier,entry=[secrets.token_urlsafe(40) for _ in range(4)]
    args=dict(client_id=old.get('client_id',DYNAMIC),ext_agent_host_id=host['id'],response_type='code',
              redirect_uri=REDIRECT,scope='openid profile email offline_access resource.invoke '+SCOPE,resource=API,
              state=state,nonce=nonce,code_challenge_method='S256',
              code_challenge=base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip('='))
    if not old:args['agent_name_hint']='MediaHUB'
    class Handler(BaseHTTPRequestHandler):
        def log_message(self,*args):pass
        def do_GET(self):
            if self.headers.get('Host')!='127.0.0.1:1455':return self.send_error(400)
            uri=urlsplit(self.path)
            if uri.path=='/'+entry:
                self.send_response(302);self.send_header('Location',BASE+'/authorize?'+urlencode(args))
                self.send_header('Cache-Control','no-store');self.end_headers();return
            q=parse_qs(uri.query)
            if uri.path!='/auth/callback' or q.get('state')!=[state]:return self.send_error(400)
            self.server.done=True
            try:
                cid=q.get('client_id',[old.get('client_id')])[0]
                if not cid or cid==DYNAMIC or (old and old['client_id']!=cid) or 'error' in q or len(q['code'])!=1:raise ValueError()
                with httpx.Client(timeout=20,trust_env=False) as c:
                    data=c.post(BASE+'/oauth/token',data=dict(client_id=cid,code=q['code'][0],code_verifier=verifier,
                        grant_type='authorization_code',redirect_uri=REDIRECT,resource=API)).raise_for_status().json()
                    sub=validate(c,data,cid,nonce,old)
                new=credentials(data,dict(uid=uid,subject=sub,client_id=cid))
                with locked():
                    if read('profile')!=old:raise ValueError()
                    write('profile',new)
                self.server.ok=True
            except Exception:pass
            self.send_response(200 if self.server.ok else 400)
            self.send_header('Content-Type','text/plain; charset=utf-8');self.send_header('Cache-Control','no-store')
            self.end_headers();self.wfile.write(('MediaHUB: доступ подтверждён.' if self.server.ok else 'MediaHUB: разрешение не получено.').encode())
    with HTTPServer(('127.0.0.1',1455),Handler) as server:
        server.timeout=2;server.done=server.ok=False
        print('Continue with ChatGPT · Откройте на том же компьютере: http://127.0.0.1:1455/'+entry,flush=True)
        end=time.monotonic()+300
        while not server.done and time.monotonic()<end:server.handle_request()
        if not server.ok:raise ValueError()


def logout():
    """Отозвать обновление сеанса и убрать токены с VM."""
    with locked():
        old=read('profile')
        if not old:return
        try:
            with httpx.Client(timeout=12,trust_env=False) as c:
                c.post(checked_endpoint(c,'revocation_endpoint'),data=dict(client_id=old['client_id'],
                    token=old['refresh_token'],token_type_hint='refresh_token')).raise_for_status()
        except Exception:print('Отзыв не подтверждён. Отключите MediaHUB также в настройках ChatGPT.')
        write('profile',{k:old[k] for k in ('uid','client_id','subject')})


if __name__=='__main__':
    os.umask(0o077)
    try:
        if sys.argv[1:]==['logout']:logout()
        elif len(sys.argv)==3 and sys.argv[1]=='login' and int(sys.argv[2])>0:login(int(sys.argv[2]))
        else:raise ValueError()
        print('Готово.')
    except Exception:sys.exit('Не удалось выполнить привязку. Проверьте порт, разрешение на использование плана и доступ к OpenAI.')


def prepare_mobile(uid,port):
    """Сформировать одноразовый запрос для локального обработчика в Android."""
    with locked():
        host=read('host') or {'id':uuid.uuid4().urn}
        write('host',host)
        old=read('profile')
        if old and (old.get('uid')!=uid or old.get('access_token')):raise PermissionError()
    state,nonce,verifier=[secrets.token_urlsafe(40) for _ in range(3)]
    redirect=f'http://127.0.0.1:{port}/auth/callback'
    args=dict(client_id=old.get('client_id',DYNAMIC),ext_agent_host_id=host['id'],
              response_type='code',redirect_uri=redirect,resource=API,
              scope='openid profile email offline_access resource.invoke '+SCOPE,
              state=state,nonce=nonce,code_challenge_method='S256',
              code_challenge=base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip('='))
    if not old:args['agent_name_hint']='MediaHUB'
    return dict(url=BASE+'/authorize?'+urlencode(args),state=state),dict(
        old=old,uid=uid,redirect=redirect,nonce=nonce,verifier=verifier,port=port)


def complete_mobile(pending,code,client_id):
    """Обменять код на сервере; вернуть клиенту только итог привязки."""
    uid=pending['uid'];old=pending['old']
    cid=client_id or old.get('client_id')
    if not cid or cid==DYNAMIC or (old and cid!=old['client_id']):raise ValueError()
    with httpx.Client(timeout=15,trust_env=False) as c:
        data=c.post(BASE+'/oauth/token',data=dict(client_id=cid,code=code,code_verifier=pending['verifier'],
            grant_type='authorization_code',redirect_uri=pending['redirect'],resource=API)).raise_for_status().json()
        sub=validate(c,data,cid,pending['nonce'],old)
    new=credentials(data,dict(uid=uid,subject=sub,client_id=cid))
    with locked():
        if read('profile')!=old:raise PermissionError()
        write('profile',new)
