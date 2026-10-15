"""Проверки VPN для каталогов и страниц: разбор конфигов и выбор маршрута без запуска движков."""
import ast
import asyncio
import base64
import ipaddress
import json
import os
import re
import secrets
import shutil
import subprocess
import time
import unittest
import zlib
from pathlib import Path

import httpx

APP = Path(__file__).resolve().parents[1] / 'app.py'
KEY = base64.b64encode(bytes(range(1, 33))).decode()
KEY2 = base64.b64encode(bytes(range(2, 34))).decode()


def load_vpn():
    """Загрузить функции и константы VPN из app.py без FastAPI-маршрутов."""
    tree = ast.parse(APP.read_text(encoding='utf-8'))
    nodes = []
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.ClassDef)) and (node.name.startswith(('vpn_', '_vpn_')) or node.name == 'VpnTunnelTransport'):
            if not node.decorator_list:
                nodes.append(node)
        elif isinstance(node, ast.Assign) and any(isinstance(x, ast.Name) and x.id.startswith('VPN_') and x.id not in {'VPN_LOCK', 'VPN_DIR', 'VPN_STATE_FILE'} for x in node.targets):
            nodes.append(node)
    scope = dict(re=re, json=json, os=os, time=time, httpx=httpx, ipaddress=ipaddress, secrets=secrets,
                 shutil=shutil, subprocess=subprocess, asyncio=asyncio, Path=Path, BASE_DIR=APP.parent,
                 VPN_DIR=Path('/nonexistent/mediahub-vpn'), log_activity=lambda *a, **k: None)
    scope['VPN_STATE_FILE'] = scope['VPN_DIR'] / 'vpn.json'
    exec(compile(ast.Module(body=nodes, type_ignores=[]), 'app.py', 'exec'), scope)
    return scope


class VpnConfigTest(unittest.TestCase):
    def setUp(self):
        self.vpn = load_vpn()

    def wg(self, extra=''):
        return (f"[Interface]\nPrivateKey = {KEY}\nAddress = 10.78.0.7/32, fd78::7/128\nDNS = 10.78.0.1\nMTU = 1280\n{extra}"
                f"\n[Peer]\nPublicKey = {KEY2}\nEndpoint = vpn.example.com:51820\nAllowedIPs = 0.0.0.0/0, ::/0\nPersistentKeepalive = 25\n")

    def test_wireguard(self):
        cfg = self.vpn['vpn_parse'](self.wg())
        self.assertEqual((cfg['kind'], cfg['address'], cfg['dns'], cfg['server']), ('wg', '10.78.0.7', '10.78.0.1', 'vpn.example.com'))
        self.assertEqual(self.vpn['_vpn_uapi_interface'](cfg['iface']), [])

    def test_amneziawg_parameters_go_to_uapi(self):
        hpk = base64.b64encode(b'\x07' * 32).decode()
        cfg = self.vpn['vpn_parse'](self.wg(f"Jc = 4\nJmin = 50\nS1 = 20\nH1 = 1\nHeaderProtectionKey = {hpk}\nRandomTrailers = on\nContentPaddingAddition = 10-100\n"))
        self.assertEqual(cfg['kind'], 'awg')
        lines = self.vpn['_vpn_uapi_interface'](cfg['iface'])
        self.assertIn('jc=4', lines)
        self.assertIn('s1=20', lines)
        self.assertIn('header_protection_key=' + '07' * 32, lines)
        self.assertIn('random_trailers=true', lines)
        self.assertIn('content_padding_addition=10-100', lines)

    def test_bad_wireguard_is_explained(self):
        with self.assertRaisesRegex(ValueError, 'PrivateKey'):
            self.vpn['vpn_parse'](self.wg().replace(KEY, 'bad'))
        with self.assertRaisesRegex(ValueError, 'Peer'):
            self.vpn['vpn_parse'](f"[Interface]\nPrivateKey = {KEY}\nAddress = 10.0.0.2/32\n")

    def test_amnezia_link(self):
        payload = json.dumps({'containers': [{'awg': {'last_config': json.dumps({'config': self.wg('Jc = 3\n')})}}]}).encode()
        packed = len(payload).to_bytes(4, 'big') + zlib.compress(payload)
        link = 'vpn://' + base64.urlsafe_b64encode(packed).decode().rstrip('=')
        self.assertEqual(self.vpn['vpn_parse'](link)['kind'], 'awg')

    def test_shadowlink_tcp_export(self):
        export = {'shadowtcp': {'address': '203.0.113.5', 'endpoint': '203.0.113.5:443', 'server_name': '203.0.113.5',
                                'credential': {'id': '12345678-1234-4234-8234-123456789abc', 'secret': list(range(32))},
                                'transport': 'https-ws', 'fallback_endpoint': '203.0.113.5:8444'},
                  'inbounds': [{'listen': '127.0.0.1', 'port': 10808, 'protocol': 'socks'}],
                  'outbounds': [{'protocol': 'blackhole'}]}
        cfg = self.vpn['vpn_parse'](json.dumps(export))
        self.assertEqual((cfg['kind'], cfg['endpoint'], cfg['transport'], cfg['fallback']),
                         ('shadowtcp', '203.0.113.5:443', 'https-ws', '203.0.113.5:8444'))
        export['shadowtcp']['credential']['secret'] = [1, 2]
        with self.assertRaisesRegex(ValueError, 'credential'):
            self.vpn['vpn_parse'](json.dumps(export))

    def test_vless_and_xray(self):
        cfg = self.vpn['vpn_parse']('vless://11111111-2222-4333-8444-555555555555@203.0.113.9:443?type=xhttp&security=tls&sni=example.org&path=%2Fx#home')
        stream = cfg['outbounds'][0]['streamSettings']
        self.assertEqual((cfg['kind'], stream['network'], stream['tlsSettings']['serverName'], stream['xhttpSettings']['path']),
                         ('vless', 'xhttp', 'example.org', '/x'))
        xray = {'outbounds': [{'protocol': 'vless', 'settings': {'vnext': [{'address': 'a.example', 'port': 443, 'users': []}]}}, {'protocol': 'freedom'}]}
        cfg = self.vpn['vpn_parse'](json.dumps(xray))
        self.assertEqual((cfg['kind'], cfg['server'], len(cfg['outbounds'])), ('xray', 'a.example', 1))

    def test_proxies(self):
        self.assertEqual(self.vpn['vpn_parse']('socks5h://u:p@203.0.113.1:1080')['url'], 'socks5://u:p@203.0.113.1:1080')
        tg = self.vpn['vpn_parse']('tg://socks?server=203.0.113.1&port=1080&user=shadowlink&pass=a%2Fb')
        self.assertEqual((tg['kind'], tg['url']), ('socks', 'socks5://shadowlink:a%2Fb@203.0.113.1:1080'))
        with self.assertRaisesRegex(ValueError, 'Формат не распознан'):
            self.vpn['vpn_parse']('просто текст')

    def test_route_follows_scopes(self):
        runtime = self.vpn['VPN_RUNTIME']
        runtime.update(proxy='socks5://u:p@127.0.0.1:18091', scopes=('pages',), proc=None)
        self.assertIsNone(self.vpn['vpn_route']('catalogs'))
        self.assertEqual(self.vpn['vpn_route']('pages'), {'proxy': 'socks5://u:p@127.0.0.1:18091'})
        runtime.update(proxy='', address='10.78.0.7', dns='10.78.0.1', scopes=('catalogs',))
        self.assertIsInstance(self.vpn['vpn_route']('catalogs')['transport'], self.vpn['VpnTunnelTransport'])

        class Dead:
            def poll(self):
                return 1
        runtime['proc'] = Dead()
        self.assertIsNone(self.vpn['vpn_route']('catalogs'))

    def test_tunnel_transport_keeps_host_and_sni(self):
        seen = {}

        async def resolve(host, source, server):
            seen['dns'] = (host, source, server)
            return ['203.0.113.80']

        async def fake_handle(transport, request):
            seen['request'] = request
            return httpx.Response(200, request=request)
        self.vpn['vpn_resolve'] = resolve
        original = httpx.AsyncHTTPTransport.handle_async_request
        httpx.AsyncHTTPTransport.handle_async_request = fake_handle
        try:
            async def run():
                transport = self.vpn['VpnTunnelTransport']('10.78.0.7', '10.78.0.1')
                async with httpx.AsyncClient(transport=transport) as client:
                    return await client.get('https://api.example.org/x')
            response = asyncio.run(run())
        finally:
            httpx.AsyncHTTPTransport.handle_async_request = original
        self.assertEqual(response.status_code, 200)
        self.assertEqual(seen['dns'], ('api.example.org', '10.78.0.7', '10.78.0.1'))
        self.assertEqual(seen['request'].url.host, '203.0.113.80')
        self.assertEqual(seen['request'].headers['host'], 'api.example.org')
        self.assertEqual(seen['request'].extensions['sni_hostname'], 'api.example.org')

    def test_engines_are_packaged(self):
        for name in ('amneziawg-go', 'shadowtcp', 'xray'):
            for arch in ('amd64', 'arm64'):
                self.assertTrue((APP.parent / 'vpn' / f'{name}-linux-{arch}.gz').exists(), f'{name} {arch}')


if __name__ == '__main__':
    unittest.main()
