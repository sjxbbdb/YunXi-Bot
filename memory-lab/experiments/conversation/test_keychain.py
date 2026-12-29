"""Exercise the keychain boundary without reading any real account secret."""
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch

from run import ACCEPTANCE, Workbench

LAB = Path(__file__).resolve().parents[2]
TARGET = LAB / "target"

# A locked item is present. Only a separate, explicitly requested grant works.
FAKE = """
from pathlib import Path
import json,sys
seen=Path(__file__).with_name('events')
def log(kind):
    with seen.open('a') as f: print(kind,file=f)
if sys.argv[1:] == ['--available']:
    log('metadata')
    print('available')
    sys.exit()
assert sys.argv[1:] == ['--session']
allowed=False
for line in sys.stdin:
    req=json.loads(line)
    if req=={'authorize': True}:
        allowed=True
        log('authorization')
        print('{"authorized":true}',flush=True)
        continue
    assert req['store'] is False and 'key' not in req and 'url' not in req
    log('api' if allowed else 'blocked')
    if allowed:
        data={'status':'completed','output':[{'type':'message','content':[{'type':'output_text','text':'{"op":"skip"}'}]}],
              'usage':{'input_tokens':7,'output_tokens':3},'model':req['model']}
        print(json.dumps({'status':200,'body':data}),flush=True)
    else:
        print('{"blocked":true}',flush=True)
"""

class KeychainTests(unittest.TestCase):
    def test_explicit_grant_can_wait_longer_than_a_normal_request(self):
        with tempfile.TemporaryDirectory(dir=ACCEPTANCE) as tmp:
            app = Workbench(TARGET/'desk/tester', Path(tmp), threading.Event())
            try:
                # Simulate thinking for four minutes, without touching the OS prompt.
                with patch.object(app, "process") as process, patch("run.selectors.DefaultSelector") as factory:
                    selector = factory.return_value.__enter__.return_value
                    selector.select.return_value = [True]
                    with patch("run.time.monotonic", side_effect=[10, 250]), patch(
                        "run.os.read", return_value=b'{"ok": true}\n'
                    ):
                        self.assertTrue(app.request("authorize", provider="openai")["ok"])
                    with patch("run.time.monotonic", side_effect=[10, 250]):
                        from run import StopRun
                        with self.assertRaises(StopRun):
                            app.request("state")
            finally:
                app.close()

    def test_no_implicit_prompt_manual_authorization_reuses_session(self):
        with tempfile.TemporaryDirectory(dir=ACCEPTANCE) as tmp:
            root = Path(tmp)
            desk = root/'lab/target/desk'
            desk.mkdir(parents=True)
            (desk.parent/'release').symlink_to(TARGET/'release')
            for name in ('tester','cloud'):
                shutil.copy2(TARGET/'desk'/name,desk/name)
            sender = desk/'YunXiOpenAI'
            sender.write_text(f'#!{sys.executable}\n'+FAKE)
            sender.chmod(0o700)
            data = root/'data/acceptance/blank'
            data.mkdir(parents=True)
            app = Workbench(desk/'tester',data,threading.Event())
            try:
                first = app.request('create',library='虚构库')
                self.assertTrue(first['ok'])
                self.assertTrue((desk/'events').exists(), 'must delegate to isolated helper before chat')
                self.assertTrue(first['ready'])
                events = lambda: (desk/'events').read_text().splitlines()
                self.assertEqual(events(), ['metadata'])
                # Query the workbench JSON directly, because the benchmark client
                # correctly stops the entire run on credential failures.
                def raw(obj):
                    app.process.stdin.write(json.dumps(obj).encode()+b'\n')
                    app.process.stdin.flush()
                    return json.loads(app.read_line())
                for _ in range(2):
                    r=raw({'op':'chat','text':'不要记录这轮对话。'})
                    self.assertFalse(r['ok'])
                    self.assertIn('授权',r['error'])
                self.assertNotIn('authorization',events())
                self.assertNotIn('api',events())
                self.assertFalse(raw({'op':'authorize','provider':'deepseek'})['ok'])
                t=app.request('add',text='暂时别写入。')['pending']['token']
                self.assertFalse(raw({'op':'authorize','provider':'openai'})['ok'])
                app.request('cancel',token=t)
                self.assertNotIn('authorization',events())
                self.assertTrue(app.request('authorize', provider='openai')['ok'])
                for lib in ('二','三'):
                    app.request('create',library=lib)
                    r=app.request('chat',text='不要记录这轮对话。')
                    self.assertEqual(r['action'],'skip')
                    self.assertFalse(r['records'])
                    self.assertEqual(r['usage']['calls'],1)
                self.assertEqual(events().count('authorization'),1)
                self.assertEqual(events().count('api'),2)
            finally:
                app.close()

    def test_transport_denial_caching_network_failures_and_single_explicit_grant(self):
        here = Path(__file__).resolve().parent
        desk = LAB / 'desk'
        with tempfile.TemporaryDirectory(dir=ACCEPTANCE) as tmp:
            test = Path(tmp) / 'vault-test'
            subprocess.run([
                'swiftc', '-swift-version', '5', '-warnings-as-errors', '-D', 'VAULT_OFFLINE_TEST',
                '-import-objc-header', desk/'KeychainUI.h', desk/'KeychainTransport.swift',
                here/'VaultOffline.swift', '-o', test,
            ], check=True, timeout=90)
            subprocess.run([test], check=True, timeout=20)
