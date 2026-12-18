import asyncio
import http.client
from http.server import ThreadingHTTPServer
import json
from pathlib import Path
import tempfile
import threading
import time
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, Mock, patch

from .ai import RelayAI, REPLY_FALLBACK, relay_request
from .store import Store
from . import tianji_bridge


class VisionFallbackTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.store = Store(Path(self.temp.name) / 'state.sqlite3')
        self.addCleanup(self.store.db.close)
        self.primary = {'id': 'rightapi_vision', 'model': 'gpt-6.1-sol',
                        'base_url': 'https://api.site/v1', 'key_name': 'right'}
        self.fallback = {'id': 'tianji_vision', 'model': 'gpt-6.1-sol',
                         'base_url': 'http://127.0.0.1:31415/v1', 'key_name': 'bridge'}
        self.config = {'providers': [dict(self.primary, id='rightapi')],
                       'vision_provider': self.primary,
                       'vision_fallback_providers': [self.fallback]}
        self.secrets = {'right': 'fixture-right-key', 'bridge': 'fixture-bridge-key'}
        self.messages = [{'role': 'user', 'content': [
            {'type': 'text', 'text': '图里有什么？'},
            {'type': 'image_url', 'image_url': {'url': 'data:image/jpeg;base64,AA=='}}]}]
        self.success = (json.dumps({'model': 'gpt-6.1-sol',
                                    'choices': [{'message': {'content': '图里有一个蓝色三角形。'}}]}), '200')

    def ai(self):
        return RelayAI(self.config, self.secrets, self.store)

    async def test_balance_failure_falls_back_and_cools_only_primary_vision(self):
        failure = (json.dumps({'error': {'code': 'insufficient_balance'}}), '403')
        with patch('cloud_social.ai.relay_request', AsyncMock(side_effect=[failure, self.success])) as request:
            result = await self.ai().reply('fixture', self.messages, {}, vision=True)
        self.assertEqual(result, ('图里有一个蓝色三角形。', 'tianji_vision'))
        self.assertEqual([c.args[0] for c in request.await_args_list],
                         [self.primary['base_url'], self.fallback['base_url']])
        self.assertEqual(request.await_args_list[0].args[2]['messages'],
                         request.await_args_list[1].args[2]['messages'])
        self.assertTrue(all(c.args[3] for c in request.await_args_list))
        self.assertGreater(self.store.get('ai_pause:rightapi_vision'), time.time())
        self.assertEqual(self.store.get('ai_pause:rightapi', 0), 0)
        self.assertEqual(self.store.get('ai_pause:tianji_vision', 0), 0)
        self.assertEqual(self.store.get('ai_count:tianji_vision'), 1)

    async def test_primary_success_makes_one_call(self):
        with patch('cloud_social.ai.relay_request', AsyncMock(return_value=self.success)) as request:
            self.assertEqual((await self.ai().reply('fixture', self.messages, {}, vision=True))[1],
                             'rightapi_vision')
        self.assertEqual(request.await_count, 1)

    async def test_paused_primary_skips_to_fallback(self):
        self.store.set('ai_pause:rightapi_vision', time.time() + 600)
        with patch('cloud_social.ai.relay_request', AsyncMock(return_value=self.success)) as request:
            self.assertEqual((await self.ai().reply('fixture', self.messages, {}, vision=True))[1],
                             'tianji_vision')
        self.assertEqual(request.await_count, 1)
        self.assertEqual(request.await_args.args[0], self.fallback['base_url'])

    async def test_both_fail_without_using_text_provider(self):
        self.config['emergency_text_provider'] = dict(self.primary, id='text_emergency')
        with patch('cloud_social.ai.relay_request', AsyncMock(return_value=('{}', '502'))) as request:
            with self.assertRaisesRegex(RuntimeError, 'no_usable_chat_provider'):
                await self.ai().reply('fixture', self.messages, {}, vision=True)
        self.assertEqual(request.await_count, 2)
        self.assertEqual(self.store.get('ai_count:text_emergency', 0), 0)

    async def test_task_and_daily_budgets_bound_fallback(self):
        for field in ('per_reply_relay_attempt_limit', 'daily_relay_attempt_limit'):
            with self.subTest(field=field):
                with tempfile.TemporaryDirectory() as folder:
                    store = Store(Path(folder) / 'state.sqlite3')
                    try:
                        config = dict(self.config, **{field: 1})
                        with patch('cloud_social.ai.relay_request', AsyncMock(return_value=('{}', '403'))) as request:
                            reply = await RelayAI(config, self.secrets, store).reply(
                                'fixture', self.messages, {}, vision=True)
                        self.assertEqual(reply, (REPLY_FALLBACK, None))
                        self.assertEqual(request.await_count, 1)
                    finally:
                        store.db.close()

    async def test_legacy_single_provider_still_works(self):
        self.config.pop('vision_fallback_providers')
        with patch('cloud_social.ai.relay_request', AsyncMock(return_value=self.success)) as request:
            reply = await self.ai().reply('fixture', self.messages, {}, vision=True)
        self.assertEqual(reply[1], 'rightapi_vision')
        self.assertEqual(request.await_count, 1)

    async def test_vision_has_at_most_two_attempts(self):
        self.config['vision_fallback_providers'].append(dict(self.fallback, id='extra'))
        with patch('cloud_social.ai.relay_request', AsyncMock(return_value=('{}', '500'))) as request:
            self.assertEqual(await self.ai().reply('fixture', self.messages, {}, vision=True),
                             (REPLY_FALLBACK, None))
        self.assertEqual(request.await_count, 2)

    async def test_text_does_not_use_vision_fallback(self):
        with patch('cloud_social.ai.relay_request', AsyncMock(return_value=('{}', '502'))) as request:
            with self.assertRaisesRegex(RuntimeError, 'no_usable_chat_provider'):
                await self.ai().reply('fixture', [{'role': 'user', 'content': '聊聊蓝色三角形'}], {})
        self.assertEqual(request.await_count, 1)
        self.assertFalse(request.await_args.args[3])


class TianjiBridgeImageTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        config_path = Path(self.temp.name) / 'config.json'
        config_path.write_text(json.dumps({'bridge_token': 'fixture-bridge-token',
                                          'api_key': 'fixture-upstream-key',
                                          'ssh_exe': 'fixture-ssh', 'ssh_target': 'fixture-target'}))
        captured = []

        def capture_handler(address, handler):
            captured.append(handler)
            return SimpleNamespace(serve_forever=lambda: None)

        with patch.object(tianji_bridge, 'ThreadingHTTPServer', side_effect=capture_handler), \
                patch.object(tianji_bridge.subprocess, 'Popen', side_effect=KeyboardInterrupt):
            with self.assertRaises(KeyboardInterrupt):
                tianji_bridge.serve(config_path)
        self.server = ThreadingHTTPServer(('127.0.0.1', 0), captured[0])
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.addCleanup(self.stop_server)

    def stop_server(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=3)

    def connection(self):
        conn = http.client.HTTPConnection('127.0.0.1', self.server.server_port, timeout=3)
        self.addCleanup(conn.close)
        return conn

    def test_image_payload_above_old_limit_is_forwarded(self):
        payload = {'model': 'gpt-6.1-sol', 'max_tokens': 700, 'messages': [
            {'role': 'user', 'content': [{'type': 'image_url', 'image_url': {
                'url': 'data:image/jpeg;base64,' + 'A' * 400000}}]}]}
        upstream = Mock()
        upstream.post.return_value = SimpleNamespace(status_code=200, content=b'{"ok":true}')
        with patch.object(tianji_bridge.httpx, 'Client') as client:
            client.return_value.__enter__.return_value = upstream
            conn = self.connection()
            conn.request('POST', '/v1/chat/completions', body=json.dumps(payload).encode(),
                         headers={'Authorization': 'Bearer fixture-bridge-token'})
            response = conn.getresponse()
            self.assertEqual(response.status, 200)
            self.assertEqual(response.read(), b'{"ok":true}')
        self.assertEqual(upstream.post.call_args.kwargs['json'], payload)

    def test_oversize_request_is_rejected_before_forwarding(self):
        with patch.object(tianji_bridge.httpx, 'Client') as client:
            conn = self.connection()
            conn.putrequest('POST', '/v1/chat/completions')
            conn.putheader('Authorization', 'Bearer fixture-bridge-token')
            conn.putheader('Content-Length', str(tianji_bridge.MAX_REQUEST_BYTES + 1))
            conn.endheaders()
            response = conn.getresponse()
            self.assertEqual(response.status, 502)
            self.assertIn(b'bridge_ValueError', response.read())
        client.assert_not_called()


class RelayTimeoutTests(unittest.IsolatedAsyncioTestCase):
    async def test_only_loopback_vision_has_longer_deadline(self):
        for base, vision, curl_timeout, exchange_timeout in (
                ('https://api.site/v1', True, '35', 40),
                ('http://127.0.0.1:31415/v1', True, '90', 95),
                ('http://localhost:31415/v1', True, '90', 95),
                ('http://[::1]:31415/v1', True, '90', 95),
                ('http://127.0.0.1:31415/v1', False, '110', 120),
                ('https://api.site/v1', False, '110', 120)):
            with self.subTest(base=base, vision=vision):
                process = Mock(returncode=0)
                process.stdin.drain = AsyncMock()
                process.stdin.is_closing.return_value = True
                process.stdout.read = AsyncMock(side_effect=[b'{"ok":true}\n200', b''])
                process.wait = AsyncMock(return_value=0)
                with patch('cloud_social.ai.asyncio.create_subprocess_exec',
                           AsyncMock(return_value=process)) as create, \
                        patch('cloud_social.ai.asyncio.wait_for', wraps=asyncio.wait_for) as wait:
                    self.assertEqual(await relay_request(base, 'fixture-key', {}, vision),
                                     ['{"ok":true}', '200'])
                args = create.await_args.args
                self.assertEqual(args[args.index('--max-time') + 1], curl_timeout)
                self.assertEqual(wait.call_args.args[1], exchange_timeout)
                self.assertEqual(args[args.index('--retry') + 1], '0')

    async def test_timeout_kills_and_drains_bridge_subprocess(self):
        process = Mock(returncode=None)
        process.stdin.is_closing.return_value = True
        process.stdout.read = AsyncMock(return_value=b'')
        process.wait = AsyncMock(return_value=-1)

        async def expire(coro, timeout):
            self.assertEqual(timeout, 95)
            coro.close()
            raise TimeoutError('fixture timeout')

        with patch('cloud_social.ai.asyncio.create_subprocess_exec',
                   AsyncMock(return_value=process)), \
                patch('cloud_social.ai.asyncio.wait_for', side_effect=expire):
            with self.assertRaises(TimeoutError):
                await relay_request('http://127.0.0.1:31415/v1', 'fixture-key', {}, True)
        process.kill.assert_called_once()
        process.stdout.read.assert_awaited_once()
        process.wait.assert_awaited_once()


if __name__ == '__main__':
    unittest.main()
