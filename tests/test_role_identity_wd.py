"""Regression tests using recorded/synthetic predictions; no model or delivery calls."""
import ast
import asyncio
import json
import tempfile
import types
import unittest
from contextlib import nullcontext
from pathlib import Path
from unittest.mock import patch

from bili_social_bot import media
from bili_social_bot.character_recognition import LocalCharacterRecognizer
from bili_social_bot.role_names import canonical_role, role_alias_map
from bili_social_bot.role_identity import (
    additional_roles, cached_identity, identity_context, local_frame_candidates,
    make_identity, output_role_conflict, parse_frame_roles, role_policy, reconcile_roles,
)


ALIASES = LocalCharacterRecognizer({}).aliases()
MAPPING = role_alias_map(ALIASES)


class NameAndGuardTests(unittest.TestCase):
    def test_exact_wd_tags_share_canonical_identity(self):
        cases = {
            'hoshiguma_yuugi': '星熊勇仪', '星熊勇儀': '星熊勇仪',
            'junko_(touhou)': '纯狐', '純狐': '纯狐',
            'hatsune_miku': '初音未来', '初音ミク': '初音未来',
            'komeiji_koishi': '古明地恋', 'Komeiji Koishi': '古明地恋',
            '蕾米莉亚·斯卡雷特': '蕾米莉亚·斯卡蕾特',
            'remilia_scarlet': '蕾米莉亚·斯卡蕾特',
            'letty_whiterock': '蕾蒂·霍瓦特洛克',
        }
        for label, expected in cases.items():
            with self.subTest(label=label):
                self.assertEqual(canonical_role(label, MAPPING), expected)

    def test_unknown_and_prose_cannot_cast_votes(self):
        for label in ('someone_unknown', '这是古明地恋', '古明地恋或早苗', '疑似古明地恋',
                      'junko_(other_series)', 'hatsune_miku_(touhou)'):
            with self.subTest(label=label):
                self.assertEqual(canonical_role(label, MAPPING), '')

    def test_ambiguous_alias_not_last_writer_wins(self):
        mapping = role_alias_map({'角色甲': ['shared'], '角色乙': ['shared']})
        self.assertEqual(canonical_role('shared', mapping), '')

    def test_multiline_records_and_duplicate_aliases(self):
        roles = parse_frame_roles('恋恋｜中；古明地恋｜高\n古明地觉｜高\n说明：不是早苗。\n早苗｜高',
                                  lambda name: canonical_role(name, MAPPING))
        self.assertEqual(roles, [('古明地恋', '高'), ('古明地觉', '高')])

    def test_prose_low_confidence_and_unscored_lists_not_votes(self):
        for text in ('说明：古明地恋｜高\n古明地觉｜高', '古明地恋｜低', '古明地恋、古明地觉',
                     '图里可能是古明地恋｜高'):
            with self.subTest(text=text):
                self.assertEqual(parse_frame_roles(text, lambda n: canonical_role(n, MAPPING)), [])

    def test_secondary_scores_preserved_without_extra_vote(self):
        rows = local_frame_candidates([('kochiya_sanae', .99), ('komeiji_koishi', .987654), ('bad_tag', .9)], MAPPING, .6)
        self.assertEqual([row['reason'] for row in rows], ['counted_primary', 'secondary_candidate', 'unmapped_tag'])
        self.assertEqual(rows[1]['score'], .987654)
        self.assertEqual(rows[1]['name'], '古明地恋')

    def test_nonfinite_or_out_of_range_scores_rejected(self):
        for score in (float('nan'), float('inf'), -1, 2):
            row = local_frame_candidates([('komeiji_koishi', score)], MAPPING, .6)[0]
            self.assertEqual(row['reason'], 'invalid_score')
            json.dumps(row, allow_nan=False)

    def test_new_wrong_names_are_blocked(self):
        identity = make_identity(['古明地恋'], ALIASES, '画面只有古明地恋。')
        for text in ('画面里的东风谷早苗在跳舞。', '早苗正在抬手。', '这位是古明地觉。',
                     '早苗的绿头发很亮。', 'Sanae在跳舞。', '初音未来在唱歌。', '早苗！',
                     '主角是早苗。', '早苗和恋恋一起跳舞。'):
            with self.subTest(text=text):
                self.assertTrue(output_role_conflict(text, identity))

    def test_comparison_setting_questions_and_persona_allowed(self):
        identity = make_identity(['古明地恋'], ALIASES, '旧描述误写东风谷早苗。')
        for text in ('这个动作让我想到东风谷早苗。', '画面里的动作让我想起东风谷早苗。',
                     '早苗在原作中的能力是引发奇迹。', '恋恋觉得这段很好玩～',
                     '不是早苗。', '我喜欢早苗。', '这位是早苗吗？', '可能是早苗。',
                     '古明地恋在跳舞。'):
            with self.subTest(text=text):
                self.assertFalse(output_role_conflict(text, identity))

    def test_comparison_cannot_mask_later_assertion(self):
        identity = make_identity(['古明地恋'], ALIASES)
        self.assertTrue(output_role_conflict('让我想到早苗，画面里的古明地觉在跳舞。', identity))
        self.assertTrue(output_role_conflict('不是早苗而是古明地觉在跳舞。', identity))

    def test_persona_name_is_checked_when_depicted(self):
        identity = make_identity(['东风谷早苗'], ALIASES)
        self.assertFalse(output_role_conflict('恋恋觉得这段好有趣～', identity))
        self.assertFalse(output_role_conflict('恋恋在这里陪你看视频～', identity))
        self.assertTrue(output_role_conflict('画面里的恋恋在跳舞。', identity))

    def test_common_words_and_nested_names_not_misidentified(self):
        identity = make_identity(['露娜萨·普莉兹姆利巴'], ALIASES)
        self.assertFalse(output_role_conflict('画面里的露娜萨在跳舞。', identity))
        self.assertFalse(output_role_conflict('画面里黑白的衣服很醒目。', identity))
        self.assertTrue(output_role_conflict('画面里的露娜切露德在跳舞。', identity))

    def test_palette_words_do_not_erase_visual_evidence(self):
        observation = '画面里黑白的衣服很醒目，背景是蓝色。'
        identity = make_identity([], ALIASES, observation)
        self.assertNotIn('雾雨魔理沙', identity['unsupported'])
        analysis = media.MediaAnalysis('OFFLINE', '测试', vision_text=observation)
        media.apply_identity(analysis, identity)
        self.assertEqual(analysis.vision_text, observation)

    def test_canonical_variants_do_not_block_supported_character(self):
        identity = make_identity(['remilia_scarlet'], ALIASES, '蕾米莉亚·斯卡雷特在跳舞。')
        self.assertEqual(identity['confirmed'], ['蕾米莉亚·斯卡蕾特'])
        self.assertFalse(output_role_conflict('蕾米莉亚·斯卡雷特在跳舞。', identity))

    def test_two_separate_pairs_not_one_group(self):
        result = additional_roles({'甲': 2, '丙': 2}, {}, {}, [], {('丙', '乙'), ('乙', '甲')}, ['甲'])
        self.assertEqual(result, ['甲'])


class IdleModelTests(unittest.TestCase):
    @patch.object(media.threading, "Timer")
    def test_overlapping_borrows_keep_model_until_last_release(self, new_timer):
        cache = media._IdleModelCache()
        with cache.borrow("model", object) as first:
            with cache.borrow("model", self.fail) as second:
                self.assertIs(first, second)
            new_timer.assert_not_called()
        expired_timer = cache._timer
        with cache.borrow("model", self.fail) as third:
            self.assertIs(first, third)
            expired_timer.cancel.assert_called_once()
            with patch.object(media.threading, "current_thread", return_value=expired_timer):
                cache._expire()
            self.assertIs(cache._models["model"], third)
        with patch.object(media.threading, "current_thread", return_value=cache._timer):
            cache._expire()
        self.assertFalse(cache._models)
        with cache.borrow("model", object) as fresh:
            self.assertIsNot(first, fresh)

    @patch.object(media.threading, "Timer")
    def test_failed_load_preserves_previous_expiry_and_use_error_releases(self, new_timer):
        cache = media._IdleModelCache()
        with cache.borrow("first", object):
            pass
        timer = cache._timer
        with self.assertRaisesRegex(ValueError, "load"):
            with cache.borrow("other", lambda: int("load")):
                self.fail("unreachable")
        self.assertIs(timer, cache._timer)
        timer.cancel.assert_not_called()
        with self.assertRaisesRegex(RuntimeError, "inference"):
            with cache.borrow("first", self.fail):
                raise RuntimeError("inference")
        self.assertEqual(new_timer.call_count, 2)
        with patch.object(media.threading, "current_thread", return_value=cache._timer):
            cache._expire()
        self.assertFalse(cache._models)


class RecordedAI:
    def __init__(self, outputs, available=True):
        self.outputs, self.calls, self.enabled = outputs, 0, available

    def vision_available(self):
        return self.enabled

    async def describe_images(self, *_args, **_kwargs):
        if not self.enabled:
            raise AssertionError('Vision must not run while unavailable')
        self.calls += 1
        return self.outputs[self.calls - 1] if self.calls <= len(self.outputs) else '不确定｜低'


class RecordedWD:
    def __init__(self, hits):
        self.hits, self.calls = hits, 0

    def available(self):
        return True

    def predict(self, _path, topk=3):
        self.calls += 1
        return self.hits


class PipelineTests(unittest.TestCase):
    def replay(self, visual, hits, frames=3, premium='', title='离线测试', available=True, cfg=None):
        owner = media.MediaAnalyzer.__new__(media.MediaAnalyzer)
        owner.ai = RecordedAI(visual, available)
        owner.character_recognizer = LocalCharacterRecognizer({})
        owner.logger = lambda *_args: None
        item = types.SimpleNamespace(bvid='OFFLINE_REGRESSION', title=title, tags=[], desc='', duration=60)
        analysis = media.MediaAnalysis(item.bvid, title,
            image_paths=[f'offline/frame_{i}.png' for i in range(frames)],
            vision_text='画面可见角色和舞台。', role_verify_text=premium)
        wd = RecordedWD(hits)
        with patch.object(media, '_borrow_wd_tagger', return_value=nullcontext(wd)), \
             patch.object(media, 'open', side_effect=AssertionError('No production file writes'), create=True):
            asyncio.run(owner._identify_characters(item, cfg or {}, analysis))
        return analysis, owner.ai.calls, wd.calls

    def test_yuugi_and_junko_cross_engine_votes(self):
        for role, tag in (('星熊勇仪', 'hoshiguma_yuugi'), ('纯狐', 'junko_(touhou)')):
            with self.subTest(role=role):
                analysis, paid, local = self.replay([role + '｜高'], [(tag, .99)], frames=1)
                self.assertEqual(analysis.role_identity['confirmed'], [role])
                self.assertEqual((paid, local), (1, 1))

    def test_multiline_people_are_both_confirmed(self):
        analysis, paid, local = self.replay(['恋恋｜高\n古明地觉｜高'] * 3, [('komeiji_koishi', .99)])
        self.assertEqual(set(analysis.role_identity['confirmed']), {'古明地恋', '古明地觉'})
        self.assertEqual((paid, local), (3, 3))

    def test_conflicting_engines_preserve_both_candidates(self):
        analysis, paid, local = self.replay(['早苗｜中'], [('komeiji_koishi', .99)], frames=8)
        self.assertEqual(analysis.role_identity['confirmed'], [])
        self.assertEqual(set(analysis.role_identity['uncertain']), {'东风谷早苗', '古明地恋'})
        self.assertEqual((paid, local), (3, 8))

    def test_secondary_candidate_is_retained_not_promoted(self):
        analysis, _, _ = self.replay(['恋恋｜高'], [('kochiya_sanae', .99), ('komeiji_koishi', .98)], frames=1)
        self.assertEqual(analysis.role_identity['confirmed'], [])
        evidence = analysis.role_identity['evidence']
        self.assertEqual(evidence['local_votes'], {'东风谷早苗': 1})
        self.assertEqual(evidence['local_frames'][0]['candidates'][1]['name'], '古明地恋')

    def test_strong_wd_without_vision_runs_locally(self):
        analysis, paid, local = self.replay([], [('komeiji_koishi', .99)], available=False)
        self.assertEqual(analysis.role_identity['confirmed'], ['古明地恋'])
        self.assertEqual((paid, local), (0, 3))

    def test_one_static_wd_hit_remains_uncertain(self):
        analysis, _, _ = self.replay(['不确定｜低'], [('komeiji_koishi', .99)], frames=1)
        self.assertEqual(analysis.role_identity['confirmed'], [])
        self.assertIn('古明地恋', analysis.role_identity['uncertain'])

    def test_unknown_english_tag_cannot_be_confirmed(self):
        analysis, _, _ = self.replay([], [('unknown_person', .99)], frames=8)
        self.assertEqual(analysis.role_identity['confirmed'], [])
        rows = analysis.role_identity['evidence']['local_frames']
        self.assertEqual(len(rows), 8)
        self.assertTrue(all(row['candidates'][0]['reason'] == 'unmapped_tag' for row in rows))

    def test_known_non_touhou_tag_normalized(self):
        analysis, _, _ = self.replay([], [('hatsune_miku', .99)])
        self.assertEqual(analysis.role_identity['confirmed'], ['初音未来'])

    def test_premium_conflict_withdraws_confirmation(self):
        analysis, _, _ = self.replay(['恋恋｜高'] * 3, [('komeiji_koishi', .99)],
                                     premium='复核结论：确认｜东风谷早苗')
        self.assertEqual(analysis.role_identity['confirmed'], [])
        self.assertIn('东风谷早苗', analysis.role_identity['uncertain'])

    def test_title_two_names_cannot_invent_cooccurrence(self):
        analysis, _, _ = self.replay(['恋恋｜高'] * 3, [('kochiya_sanae', .99)],
                                     title='古明地恋与东风谷早苗对比')
        self.assertEqual(analysis.role_identity['confirmed'], [])

    def test_visual_tie_does_not_choose_insertion_order(self):
        cfg = {'character_vote_frames': 4}
        analysis, _, _ = self.replay(['恋恋｜高', '恋恋｜高', '早苗｜高', '早苗｜高'], [], frames=4, cfg=cfg)
        self.assertEqual(analysis.role_identity['confirmed'], [])
        self.assertEqual(set(analysis.role_identity['uncertain']), {'古明地恋', '东风谷早苗'})


class CacheAndIntegrationTests(unittest.TestCase):
    def test_policy_changes_only_role_verdict_not_media_key(self):
        identity = make_identity(['古明地恋'], ALIASES)
        identity['policy'] = role_policy({})
        self.assertEqual(cached_identity(identity, ALIASES, '', {})['confirmed'], ['古明地恋'])
        for cfg in ({'wd_min_score': .9}, {'character_wd_frames': 12},
                    {'character_vote_frames': 5}, {'character_vote_enabled': False}):
            with self.subTest(cfg=cfg):
                changed = cached_identity(identity, ALIASES, '', cfg)
                self.assertEqual(changed['confirmed'], [])
                self.assertEqual(changed['uncertain'], ['古明地恋'])
                self.assertEqual(changed['source'], 'cached-policy-needs-verification')
        self.assertIn('已确认：古明地恋', identity_context(identity))

    def test_cache_load_upgrades_legacy_warning_and_clears_bad_draft(self):
        with tempfile.TemporaryDirectory() as folder:
            owner = media.MediaAnalyzer.__new__(media.MediaAnalyzer)
            owner.cache_dir = Path(folder)
            owner.character_recognizer = LocalCharacterRecognizer({})
            image = Path(folder) / 'frame.png'
            image.write_bytes(b'placeholder')
            path = owner._cache_file('BV_OFFLINE', 'cachekey')
            path.parent.mkdir(parents=True)
            payload = {'cache_key': 'cachekey', 'analysis': {
                'bvid': 'BV_OFFLINE', 'image_paths': [str(image)],
                'vision_text': '【角色识别·未确认｜优先读这段】无法确认角色。',
                'subtitle_text': '保留已经获取的字幕',
                'comment_draft': '画面里的早苗在跳舞。',
            }}
            path.write_text(json.dumps(payload, ensure_ascii=False), encoding='utf-8')
            result = owner._load_analysis_cache('BV_OFFLINE', 'cachekey', 0, role_cfg={})
            self.assertIsNotNone(result)
            self.assertEqual(result.comment_draft, '')
            self.assertEqual(result.subtitle_text, '保留已经获取的字幕')
            self.assertEqual(result.role_identity['version'], 2)
            self.assertEqual(result.role_identity['confirmed'], [])

    def test_cache_load_applies_current_guard_even_when_policy_unchanged(self):
        with tempfile.TemporaryDirectory() as folder:
            owner = media.MediaAnalyzer.__new__(media.MediaAnalyzer)
            owner.cache_dir = Path(folder)
            owner.character_recognizer = LocalCharacterRecognizer({})
            identity = make_identity(['古明地恋'], ALIASES)
            identity['policy'] = role_policy({})
            path = owner._cache_file('BV_OFFLINE', 'cachekey')
            path.parent.mkdir(parents=True)
            path.write_text(json.dumps({'cache_key': 'cachekey', 'analysis': {
                'role_identity': identity, 'comment_draft': '早苗正在抬手。',
            }}, ensure_ascii=False), encoding='utf-8')
            result = owner._load_analysis_cache('BV_OFFLINE', 'cachekey', 0, role_cfg={})
            self.assertEqual(result.role_identity['confirmed'], ['古明地恋'])
            self.assertEqual(result.comment_draft, '')

    def test_media_invokes_local_vote_pipeline_without_vision(self):
        tree = ast.parse(Path(media.__file__).read_text(encoding='utf-8-sig'))
        node = next(n for n in ast.walk(tree) if isinstance(n, ast.If)
                    and any(isinstance(k, ast.Call) and isinstance(k.func, ast.Attribute)
                            and k.func.attr == '_identify_characters' for stmt in n.body for k in ast.walk(stmt)))
        condition = compile(ast.Expression(node.test), '<condition>', 'eval')
        self.assertTrue(eval(condition, {'cfg': {}, 'analysis': types.SimpleNamespace(image_paths=['x'])}))
        self.assertFalse(eval(condition, {'cfg': {'character_vote_enabled': False},
                                          'analysis': types.SimpleNamespace(image_paths=['x'])}))

    def test_final_guard_is_after_retry_before_reservation_or_delivery(self):
        tree = ast.parse(Path(media.__file__).with_name('bot.py').read_text(encoding='utf-8-sig'))
        gate = next(n for n in ast.walk(tree) if isinstance(n, ast.If)
                    and any(isinstance(k, ast.Call) and isinstance(k.func, ast.Name)
                            and k.func.id == 'output_role_conflict' for k in ast.walk(n.test)))
        functions = [n for n in ast.walk(tree) if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))
                     and n.lineno < gate.lineno < n.end_lineno]
        function = min(functions, key=lambda n: n.end_lineno - n.lineno)
        calls = [n for n in ast.walk(function) if isinstance(n, ast.Call)]
        validations = [n.lineno for n in calls if isinstance(n.func, ast.Name) and n.func.id == 'validate_comment']
        deliveries = [n.lineno for n in calls if isinstance(n.func, ast.Attribute)
                      and n.func.attr in ('reserve_video_comment', 'send_video_comment_guarded')]
        self.assertTrue(validations and deliveries)
        self.assertGreater(gate.lineno, max(validations))
        self.assertLess(gate.lineno, min(deliveries))
        identity = make_identity(['古明地恋'], ALIASES)
        env = {'ok': True, 'safe_text': '画面里的早苗在跳舞。', 'analysis': types.SimpleNamespace(role_identity=identity),
               'output_role_conflict': output_role_conflict}
        exec(compile(ast.Module([gate], []), '<actual final gate>', 'exec'), env)
        self.assertFalse(env['ok'])


class EvidenceReviewTests(unittest.TestCase):
    def evidence(self, name, other, count=5):
        return {
            'local_frames': [{'image': str(i), 'candidates': [
                {'name': name, 'score': .98, 'reason': 'counted_primary'}]}
                for i in range(count)],
            'visual_frames': [{'roles': [{'name': n, 'confidence': '高'}]} for n in (name, other)],
            'visual_votes': {name: 1, other: 1},
        }

    def test_visual_tie_and_independent_local_lead(self):
        ev = self.evidence('博丽灵梦', '雾雨魔理沙')
        self.assertEqual(reconcile_roles([], ev, '', ''), ['博丽灵梦'])
        self.assertEqual(reconcile_roles([], ev, '', '', '雾雨魔理沙'), [])
        ev['local_frames'] = [ev['local_frames'][0]] * 8
        self.assertEqual(reconcile_roles([], ev, '标签：博丽灵梦', ''), [])

    def test_no_metadata_only_or_opposing_high_consensus(self):
        self.assertEqual(reconcile_roles([], {}, '标题：古明地觉', ''), [])
        ev = self.evidence('古明地觉', '古明地恋')
        ev['visual_frames'].append(ev['visual_frames'][1])
        self.assertEqual(reconcile_roles([], ev, '标签：古明地觉', ''), [])

    def test_sisters_and_shared_scene(self):
        ev = self.evidence('古明地觉', '古明地恋')
        args = (['古明地恋'], ev, '标签：古明地觉', '')
        self.assertEqual(reconcile_roles(*args), ['古明地觉'])
        self.assertEqual(reconcile_roles(*args, '古明地恋'), ['古明地恋'])
        ev['coobserved_pairs'] = [('古明地恋', '古明地觉')]
        self.assertEqual(reconcile_roles(*args), ['古明地恋'])

    def test_toy_does_not_introduce_a_second_character(self):
        ev = self.evidence('爱丽丝', '因幡帝')
        names = ['爱丽丝', '因幡帝']
        self.assertEqual(reconcile_roles(names, ev, '', '粉色兔子玩偶'), ['爱丽丝'])
        self.assertEqual(reconcile_roles(names, ev, '标签：因幡帝', '兔子玩偶'), names)
        self.assertEqual(reconcile_roles(names, ev, '', '两个人同框'), names)

    def test_strong_repeated_local_evidence_with_only_medium_opposition(self):
        ev = self.evidence('魂魄妖梦', '古明地恋', 6)
        ev['visual_frames'] = [{'roles': [{'name': '古明地恋', 'confidence': '中'}]}]
        ev['visual_votes'] = {'古明地恋': 1}
        self.assertEqual(reconcile_roles([], ev, '', ''), [])
        self.assertEqual(reconcile_roles([], ev, '', '背景出现 Myon 字样'), ['魂魄妖梦'])
        ev['visual_frames'][0]['roles'][0]['confidence'] = '高'
        self.assertEqual(reconcile_roles([], ev, '', '背景出现 Myon 字样'), [])

    def test_secondary_needs_support_when_another_tag_matches(self):
        ev = self.evidence('铃仙', '爱丽丝')
        ev['local_frames'][0]['candidates'].append(
            {'name': '纯狐', 'score': .99, 'reason': 'secondary_candidate'})
        self.assertEqual(reconcile_roles(['铃仙', '爱丽丝'], ev, '标签：铃仙、纯狐', ''), ['铃仙'])


if __name__ == '__main__':
    unittest.main()
