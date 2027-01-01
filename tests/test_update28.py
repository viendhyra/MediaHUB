"""Проверка настоящего фрагмента обновлятора и резервной загрузки."""
import hashlib
import io
import json
import os
from pathlib import Path
import subprocess
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from unittest.mock import patch

import system_setup as setup


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        """Вернуть тестовую версию только по адресу проверки."""
        self.send_response(200 if self.path == '/api/version' else 404)
        self.end_headers()
        self.wfile.write(b'{"name":"MediaHub","version":"23.08"}')


class Update(unittest.TestCase):
    @unittest.skipUnless(Path('/proc/net/tcp').exists(), 'Linux')
    def test_listener(self):
        """Проверить привязки, старую версию и чужой PID."""
        script = (Path(__file__).resolve().parents[1]/'scripts/update.sh').read_text()
        probe = script[script.index('check_version() {'):script.index('for ((i=0;i<40')]
        for address in ['127.0.0.1', '127.0.0.2', '0.0.0.0']:
            with HTTPServer((address, 0), Handler) as server:
                thread = threading.Thread(target=server.serve_forever, daemon=True)
                thread.start()
                try:
                    for pid, version, ok in [(os.getpid(), '23.08', True), (os.getpid(), '23.00', False), ('$$', '23.08', False)]:
                        result = subprocess.run(['bash','-c',probe+f'PORT={server.server_port}; VERSION={version}; check_version {pid}'],capture_output=True,timeout=5)
                        self.assertEqual(result.returncode == 0, ok, result.stderr)
                finally:
                    server.shutdown()
                    thread.join()

    def test_fallback(self):
        """Разрешить только подходящий архив с верной суммой."""
        data = b'test'
        asset = {'name':'Prowlarr.master.3.2.1.1.linux-core-x64.tar.gz','digest':'sha256:'+hashlib.sha256(data).hexdigest()}
        release = json.dumps({'tag_name':'v3.2.1.1','assets':[asset]}).encode()
        with tempfile.TemporaryDirectory() as td:
            archive = Path(td)/'test.tar.gz'
            for arch, body, valid in [('x64', data, True), ('arm64', data, False), ('x64', b'bad', False)]:
                with patch.object(setup.urllib.request, 'urlopen', return_value=io.BytesIO(release)), patch.object(setup,'run',side_effect=lambda cmd: archive.write_bytes(body)):
                    if valid:
                        setup._download_prowlarr(arch, archive)
                    else:
                        with self.assertRaises(RuntimeError):
                            setup._download_prowlarr(arch, archive)
