"""Ordinary visual routing uses real history without creating model probes."""
import copy
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import AsyncMock, patch

from PIL import Image

from bili_social_bot.ai import AIClient
from bili_social_bot.ai_runtime_status import record_event
from bili_social_bot.vision_routing import VisionRouting


PROVIDERS = [
    {'name': 'first', 'base_url': 'https://visual.invalid/v1', 'model': 'first-model', 'api_key': 'fake'},
    {'name': 'second', 'base_url': 'https://visual.invalid/v1', 'model': 'second-model', 'api_key': 'fake'},
]


class VisionRoutingTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.path = Path(self.folder.name) / 'events.jsonl'
        self.now = time.time()
        self.router = VisionRouting(self.path)

    def history(self, first=4, second=10, total=10, *, purpose='vision', now=None):
        stamp = self.now if now is None else now
        for provider, successes in zip(PROVIDERS, (first, second)):
            for index in range(total):
                record_event(self.path, kind='vision', provider=provider['base_url'],
                             model=provider['model'], success=index < successes,
                             purpose=purpose, now=stamp - total + index)

    def test_reliable_primary_precedes_degraded_provider(self):
        self.history()
        self.assertEqual(self.router.order(PROVIDERS, now=self.now), PROVIDERS[::-1])

    def test_short_samples_missing_and_damaged_history_keep_configured_order(self):
        self.assertEqual(self.router.order(PROVIDERS, now=self.now), PROVIDERS)
        self.path.write_text('broken\n[]\n{"time":null}\n', encoding='utf-8')
        self.history(first=0, second=9, total=9)
        self.assertEqual(VisionRouting(self.path).order(PROVIDERS, now=self.now), PROVIDERS)

    def test_role_text_other_models_and_old_samples_do_not_rank_primary(self):
        self.history(purpose='role_vision')
        self.history(now=self.now - VisionRouting.WINDOW_SECONDS - 20)
        for provider in PROVIDERS:
            record_event(self.path, kind='text', provider=provider['base_url'], model=provider['model'], success=False, now=self.now)
        for i in range(10):
            record_event(self.path, kind='vision', provider='https://other.invalid/v1',
                         model='second-model', success=True, purpose='vision', now=self.now - i)
        self.assertEqual(self.router.order(PROVIDERS, now=self.now), PROVIDERS)

    def test_legacy_events_can_rank_and_cached_samples_expire(self):
        self.history(purpose='', now=self.now - VisionRouting.WINDOW_SECONDS + 11)
        self.assertEqual(self.router.order(PROVIDERS, now=self.now), PROVIDERS[::-1])
        self.assertEqual(self.router.order(PROVIDERS, now=self.now + 20), PROVIDERS)

    def test_small_difference_does_not_reorder(self):
        self.history(first=8, second=9)
        self.assertEqual(self.router.order(PROVIDERS, now=self.now), PROVIDERS)

    def test_reads_are_cached_and_bounded(self):
        self.history()
        self.router.order(PROVIDERS, now=self.now)
        with patch.object(Path, 'open', side_effect=AssertionError('Repeated history read')):
            self.assertEqual(self.router.order(PROVIDERS, now=self.now + 1), PROVIDERS[::-1])
        self.path.write_bytes(b'x' * (VisionRouting.MAX_HISTORY_BYTES + 1) + b'\n')
        self.history()
        self.assertEqual(VisionRouting(self.path).order(PROVIDERS, now=self.now), PROVIDERS[::-1])

    def test_sustained_failures_slow_probes_and_keep_fallback(self):
        self.history(first=3, second=20, total=20)
        self.assertEqual(self.router.order(PROVIDERS, now=self.now), PROVIDERS[::-1])
        restart = VisionRouting(self.path)
        self.assertEqual(restart.order(PROVIDERS, now=self.now+3601), PROVIDERS[::-1])
        self.assertEqual(restart.order(PROVIDERS, now=self.now+14401), PROVIDERS)
        self.assertEqual(self.router.order(PROVIDERS, now=self.now+14402), PROVIDERS[::-1])
        self.history(first=40, second=40, total=40, now=self.now+14500)
        self.assertEqual(restart.order(PROVIDERS, now=self.now+14501), PROVIDERS)

    def test_recovery_slot_is_shared_between_processes(self):
        self.history()
        self.assertEqual(self.router.order(PROVIDERS, now=self.now), PROVIDERS[::-1])
        probe_time = self.now + VisionRouting.PROBE_SECONDS + 1
        code = ('import json,sys; from pathlib import Path; '
                'from bili_social_bot.vision_routing import VisionRouting; '
                'p=json.loads(sys.argv[2]); print(VisionRouting(Path(sys.argv[1])).order(p,now=float(sys.argv[3]))[0]["name"])')
        command = [sys.executable, '-B', '-c', code, str(self.path), json.dumps(PROVIDERS), str(probe_time)]
        workers = [subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True) for _ in range(2)]
        names = []
        for worker in workers:
            output, error = worker.communicate(timeout=20)
            self.assertEqual(worker.returncode, 0, error)
            names.append(output.strip())
        self.assertCountEqual(names, ['first', 'second'])
        self.assertEqual(VisionRouting(self.path).order(PROVIDERS, now=probe_time + 1), PROVIDERS[::-1])


class VisionRoutingEntryTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / 'events.jsonl'
        self.image = Path(self.temp.name) / 'fixture.png'
        Image.new('RGB', (64, 64), 'red').save(self.image)
        now = time.time()
        for provider in PROVIDERS:
            for i in range(10):
                record_event(self.path, kind='vision', provider=provider['base_url'], model=provider['model'],
                             success=provider['name'] == 'second', purpose='vision', now=now - 10 + i)
        self.ai = AIClient({'enabled': True, 'model': 'first-model', 'api_key': 'fake',
                            'base_url': 'https://visual.invalid/v1', 'vision_providers': copy.deepcopy(PROVIDERS),
                            'runtime_event_file': str(self.path), 'empty_response_retry_enabled': False})
        self.ai.chat = AsyncMock(return_value='画面中有红色方块。')
        silence = patch('bili_social_bot.utils.append_log')
        silence.start()
        self.addCleanup(silence.stop)

    async def test_normal_entry_uses_stable_provider_and_stops_on_success(self):
        self.assertTrue(await self.ai.describe_images([self.image]))
        self.assertEqual(self.ai.chat.await_count, 1)
        self.assertEqual(self.ai.chat.call_args.kwargs['model'], 'second-model')

    async def test_existing_cooldown_wins_over_order_and_recovery(self):
        self.ai._premium_provider_blocked_until[self.ai._provider_id(PROVIDERS[1])] = time.time() + 300
        self.assertTrue(await self.ai.describe_images([self.image]))
        self.assertEqual(self.ai.chat.call_args.kwargs['model'], 'first-model')
        self.assertFalse(self.path.with_name('events.vision-probes.sqlite3').exists())

    async def test_real_task_recovery_can_fail_over_once(self):
        self.ai._vision_routing.order(PROVIDERS)
        later = time.time() + VisionRouting.PROBE_SECONDS + 1
        self.ai.chat.side_effect = [RuntimeError('empty_response'), '画面中有红色方块。']
        with patch('bili_social_bot.vision_routing.time.time', return_value=later):
            self.assertTrue(await self.ai.describe_images([self.image]))
        self.assertEqual([c.kwargs['model'] for c in self.ai.chat.call_args_list], ['first-model', 'second-model'])


if __name__ == '__main__':
    unittest.main()
