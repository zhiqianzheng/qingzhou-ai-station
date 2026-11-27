import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).parent))
import backend as b

class SetupTests(unittest.TestCase):
    def test_public_address_matches_funnel_root_forwarding_to_station(self):
        web = {
            'demo.ts.net:10000': {'Handlers': {'/': {'Proxy': 'http://127.0.0.1:18769'}}},
            'demo.ts.net:8443': {'Handlers': {'/': {'Proxy': 'http://127.0.0.1:8317'}}},
            'demo.ts.net:443': {'Handlers': {
                '/': {'Proxy': 'http://127.0.0.1:8317'},
                '/rk3568': {'Proxy': 'http://127.0.0.1:18770'},
            }},
        }
        allowed = dict.fromkeys(web, True)
        with patch.object(b, 'tailscale', return_value='tailscale'), patch.object(b, 'run') as run:
            config = {'Web': web, 'AllowFunnel': allowed}
            run.return_value = json.dumps(config)
            self.assertEqual(b.public_base_url(8317), 'https://demo.ts.net/v1')
            self.assertIsNone(b.public_base_url(18770))
            allowed['demo.ts.net:443'] = False
            run.return_value = json.dumps(config)
            self.assertEqual(b.public_base_url(8317), 'https://demo.ts.net:8443/v1')
            allowed['demo.ts.net:8443'] = False
            run.return_value = json.dumps(config)
            self.assertIsNone(b.public_base_url(8317))

    def test_public_dns_uses_public_relay_addresses_only(self):
        answers = [
            'Server: 1.1.1.1\nAddress: 1.1.1.1#53\n\nName: demo.ts.net\nAddress: 100.126.45.127\nAddress: 208.111.34.11',
            'Server: 1.1.1.1\nAddress: 1.1.1.1\n\nName: demo.ts.net\nAddresses: 2607:f740:0:3f::2f0',
        ]
        with patch.object(b.shutil, 'which', return_value='nslookup'), patch.object(b, 'run', side_effect=answers):
            self.assertEqual(b.public_relay_addresses('demo.ts.net'), ['208.111.34.11', '2607:f740:0:3f::2f0'])

    def test_public_connectivity_uses_the_working_relay_for_a_real_chat(self):
        model_list = {'data': [{'id': 'demo-model'}]}
        completion = {'choices': [{'message': {'content': 'OK'}}]}
        with patch.object(b, 'settings', return_value=(8317, 'test-key')), \
                patch.object(b, 'public_base_url', return_value='https://demo.ts.net/v1'), \
                patch.object(b, 'public_relay_addresses', return_value=['208.111.34.11', '208.111.35.209']), \
                patch.object(b, 'public_api_request', side_effect=[TimeoutError, (200, model_list), (200, completion)]) as request:
            self.assertIn('demo-model 的实际回复：OK', b.test_public_connectivity('demo-model'))
            self.assertEqual(request.call_args.args[1:4], ('208.111.35.209', 'test-key', '/chat/completions'))
            payload = request.call_args.args[4]
            self.assertEqual(payload['model'], 'demo-model')
            self.assertTrue(payload['messages'][0]['content'])

            request.reset_mock()
            request.side_effect = None
            request.return_value = (401, {})
            with self.assertRaisesRegex(RuntimeError, '鉴权未通过.*401'):
                b.test_public_connectivity('demo-model')
            self.assertEqual(request.call_count, 1)

            request.side_effect = [(200, model_list), (200, {'choices': [{'message': {'content': ' '}}]})]
            with self.assertRaisesRegex(RuntimeError, '未返回有效文字回复'):
                b.test_public_connectivity('demo-model')

            request.side_effect = [(200, model_list), (429, {})]
            with self.assertRaisesRegex(RuntimeError, '对话请求返回 HTTP 429'):
                b.test_public_connectivity('demo-model')

    def test_fresh_setup_preserves_key_and_uses_loopback(self):
        with tempfile.TemporaryDirectory() as d:
            base=Path(d); binary=base/'binary';binary.touch()
            with patch.multiple(b,STATE=base/'state',CONFIG=base/'cfg/config.yaml',AUTH=base/'auth',BIN=binary,UNIT=base/'units/core.service'):
                with patch.object(b,'run'):
                    b.configure();port,key=b.settings();before=b.CONFIG.read_bytes();b.configure()
                    self.assertEqual(port,8317);self.assertTrue(key.startswith('sk-station-'))
                    self.assertEqual(b.CONFIG.read_bytes(),before)
                    if not b.WINDOWS:self.assertEqual(b.CONFIG.stat().st_mode&0o777,0o600)
                    self.assertIn('127.0.0.1',before.decode())
    def test_accounts_tolerate_bad_files(self):
        with tempfile.TemporaryDirectory() as d,patch.object(b,'AUTH',Path(d)):
            (b.AUTH/'good.json').write_text('{"type":"codex","email":"demo@example.com"}')
            (b.AUTH/'bad.json').write_text('{')
            self.assertEqual(b.accounts(),'demo@example.com')
