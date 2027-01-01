import ast,ipaddress,unittest,os,subprocess
from pathlib import Path
from unittest.mock import patch
from system_setup import https_nginx_config

def getfn(name):
    node=next(n for n in ast.parse(Path(__file__).parents[1].joinpath("app.py").read_text()).body if getattr(n,"name","")==name)
    scope=dict(ipaddress=ipaddress,os=os,subprocess=subprocess)
    exec(compile(ast.Module(body=[node],type_ignores=[]),'helpers','exec'),scope)
    return scope[name]
class DomainUI(unittest.TestCase):
    def test_dns(self):
        check=getfn("https_readiness")
        with patch("socket.getaddrinfo",return_value=[(0,0,0,"",("1.1.1.1",0))]):
            self.assertTrue(check("my.example.org","1.1.1.1")["match"])
            self.assertFalse(check("my.example.org","8.8.8.8")["match"])
            with self.assertRaises(ValueError):check("my.example.org","192.168.1.10")
        with patch("socket.getaddrinfo",return_value=[(0,0,0,"",("127.0.0.1",0))]):
            self.assertFalse(check("my.example.org")["public"])
    def test_expiry(self):
        with patch("subprocess.run",side_effect=[subprocess.CompletedProcess([],0,"notAfter=May  6 00:00:00 2030 GMT\n"),subprocess.CompletedProcess([],0,"active\n")]):
            v=getfn("https_cert_info")({"active":True,"domain":"my.example.org"})
            self.assertTrue(v["renewal"])
            self.assertGreater(v["expires"],1800000000)
    def test_challenge_only(self):
        c=https_nginx_config("my.example.org",8090)
        self.assertIn("return 404",c)
        self.assertNotIn("proxy_pass",c)
