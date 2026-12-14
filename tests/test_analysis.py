"""Offline tests for the video-analysis pipeline (analysis/*, analyzer.py).

Every observation record, model response, HTTP response and state file below is a MOCK fixture,
hand-written for these tests. No test touches the network or runs yt-dlp/ffmpeg.
"""
import contextlib
import copy
import email.message
import io
import json
import os
import socket
import subprocess
import sys
import tempfile
import unittest
import urllib.error
import urllib.request
import urllib.response
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import analyzer  # noqa: E402
from analysis import CLASSIFIER_VERSION, PROMPT_VERSION  # noqa: E402
from analysis import dedup, gemini, media, rules  # noqa: E402
from analysis import schema as sc  # noqa: E402
from analysis import validate as val  # noqa: E402

FAKE_KEY = 'AIzaSyMOCK_TEST_KEY_0123456789abcdef'
NOW = datetime(2026, 12, 14, 3, 0, tzinfo=timezone.utc)


# ------------------------------------------------------------------ MOCK fixtures
def claim(status='unknown', s=None, e=None, note='MOCK'):
  return {'status': status, 'start_s': s, 'end_s': e, 'note': note}


def mock_record(**over):
  """MOCK observation record: one-tap runner, short loop, nothing else observed."""
  r = {
    'footage_type': 'gameplay', 'creator_presence': 'none', 'game_scope': 'mobile_casual', 'gameplay_presence': 'observed', 'gameplay_seconds': 40, 'promotional_suspected': False,
    'game_hint': None,
    'evidence': [
      {'start_s': 2, 'end_s': 6, 'dimension': 'core_mechanic', 'status': 'observed', 'observation': 'MOCK chạm để nhảy'},
      {'start_s': 6, 'end_s': 30, 'dimension': 'gameplay_loop', 'status': 'observed', 'observation': 'MOCK chạy → chết → chơi lại'},
      {'start_s': None, 'end_s': None, 'dimension': 'progression', 'status': 'unknown', 'observation': 'MOCK không thấy'},
      {'start_s': 10, 'end_s': 20, 'dimension': 'complexity', 'status': 'observed', 'observation': 'MOCK một thao tác'},
    ],
    'signals': {
      'mechanics': [{'name': 'MOCK chạm để nhảy', 'start_s': 2, 'end_s': 6}],
      'mechanics_interact': claim(), 'repetitive_loop': claim('observed', 6, 30),
      'progression_changes_gameplay': claim(), 'meta_systems': [], 'level_goal_strategy': claim(),
      'decision_depth': claim('absent_in_this_video'), 'complexity': 'low', 'ui_only_elements': [],
    },
    'limitations': 'MOCK',
  }
  for k, v in over.items():
    if k in r['signals']:
      r['signals'][k] = v
    else:
      r[k] = v
  return r


def iso_ago(**kw):
  return (NOW - timedelta(**kw)).isoformat().replace('+00:00', 'Z')


def mock_video(vid, views, *, platform='youtube', hours=1, dur=45, title=None, genres=('casual',), url=None, thumb=None):
  return {'id': vid, 'platform': platform, 'title': title or ('MOCK title ' + vid), 'views': views,
          'duration_seconds': dur, 'published_at': iso_ago(hours=hours), 'genres': list(genres),
          'url': url or ('https://www.youtube.com/watch?v=' + vid[3:] if platform == 'youtube' else 'https://example.invalid/' + vid),
          'video_id': vid[3:] if platform == 'youtube' else None, 'thumbnail': thumb or ''}


def mock_state(videos, updated=None):
  return {'updated_at': updated or iso_ago(hours=2), 'videos': videos}


class FakeClient:
  """MOCK Gemini client: records calls, returns scripted responses."""
  def __init__(self, script=None, models=('models/gemini-flash-lite-latest', 'models/gemini-3.8-flash')):
    self.script = list(script or [])
    self.models = [{'name': m, 'supportedGenerationMethods': ['generateContent']} for m in models]
    self.calls = []
    self.requests = 0
    self.usage = {'promptTokenCount': 0, 'candidatesTokenCount': 0, 'totalTokenCount': 0}
    self.uploaded, self.deleted = [], []

  def redact(self, t):
    return gemini.redact(t, FAKE_KEY)

  def list_models(self):
    self.requests += 1
    return self.models

  def find_model(self, model):
    return gemini.Client.find_model(self, model, self.models)

  def generate(self, model, parts, schema=None, *, system=None, media_resolution=None, **_):
    self.requests += 1
    self.calls.append({'model': model, 'parts': parts, 'schema': schema})
    item = self.script.pop(0) if self.script else None
    if callable(item):
      item = item(parts, schema)
    if item is None:
      item = mock_record()
    if isinstance(item, BaseException):
      raise item
    self.usage['promptTokenCount'] += 100
    self.usage['candidatesTokenCount'] += 10
    return copy.deepcopy(item), {'promptTokenCount': 100, 'candidatesTokenCount': 10}

  def upload_file(self, path, mime_type='video/mp4', display_name=None):
    self.requests += 2
    self.uploaded.append(str(path))
    return {'name': 'files/mock%d' % len(self.uploaded), 'uri': 'https://generativelanguage.googleapis.com/v1beta/files/mock'}

  def wait_active(self, name):
    return {'name': name, 'uri': 'https://generativelanguage.googleapis.com/v1beta/' + name, 'mimeType': 'video/mp4', 'state': 'ACTIVE'}

  def delete_file(self, name):
    self.deleted.append(name)


def run_main(tmp, argv, client=None, state=None, env_key=True, logs=None, now_dt=NOW, **kw):
  """Run analyzer.main offline with a MOCK client. Returns (exit_code, stdout)."""
  state_path = Path(tmp) / 'state.json'
  if state is not None:
    state_path.write_text(json.dumps(state), encoding='utf-8')
  env = {'GEMINI_API_KEY': FAKE_KEY} if env_key else {}
  out = io.StringIO()
  logs = logs if logs is not None else []
  with mock.patch.dict(os.environ, env, clear=False), mock.patch.object(gemini, 'KEY_FILE', Path(tmp) / 'no_key'), \
       contextlib.redirect_stdout(out):
    if not env_key:
      os.environ.pop('GEMINI_API_KEY', None)
    code = analyzer.main(['--state', str(state_path), '--out', str(Path(tmp) / 'out')] + argv,
                         client_factory=(lambda k: client) if client is not None else None, now=lambda: now_dt,
                         sleep=lambda s: None, clock=lambda: 0.0, log=logs.append, fetch=lambda u: None, **kw)
  return code, out.getvalue()


def load_out(tmp, name):
  return json.loads((Path(tmp) / 'out' / name).read_text(encoding='utf-8'))


# ------------------------------------------------------------------ rules (brief §9 acceptance tests 1–4)
class RulesTests(unittest.TestCase):
  def test_1_simple_movement_without_progression_never_asserts_no_meta(self):
    rec = mock_record(repetitive_loop=claim('unknown'), complexity='unknown',
                      evidence=[{'start_s': 1, 'end_s': 9, 'dimension': 'core_mechanic', 'status': 'observed', 'observation': 'MOCK di chuyển'}])
    c = rules.classify(rec)
    self.assertIn(c['game_type'], ('Uncertain', 'Hyper-casual'))
    self.assertEqual(c['game_type'], 'Uncertain')
    self.assertNotIn('không có meta', c['rationale'])
    self.assertTrue(any('tiến trình' in m for m in c['missing_evidence']))
    self.assertEqual(c['confidence'], 'low')

  def test_1b_hyper_casual_from_observed_loop_keeps_absence_disclaimer(self):
    c = rules.classify(mock_record())
    self.assertEqual(c['game_type'], 'Hyper-casual')
    self.assertIn('không có nghĩa game không có meta', c['rationale'])
    self.assertNotEqual(c['confidence'], 'high')       # absence-based class is capped
    self.assertEqual(c['alt_class'], 'Hybrid-casual')  # progression unknown
    self.assertTrue(c['rule_trace'][-1].startswith('R5'))

  def test_2_collect_purchase_stronger_collection_is_hybrid_candidate(self):
    rec = mock_record(
      progression_changes_gameplay=claim('observed', 17, 23, 'MOCK mua nâng cấp, sau đó xe gom nhiều tài nguyên hơn'),
      meta_systems=[{'system': 'shop', 'interaction': 'interacted', 'affects_core_gameplay': 'observed',
                     'start_s': 15, 'end_s': 18, 'note': 'MOCK shop'}])
    rec['evidence'].append({'start_s': 17, 'end_s': 23, 'dimension': 'progression', 'status': 'observed', 'observation': 'MOCK'})
    c = rules.classify(rec)
    self.assertEqual(c['game_type'], 'Hybrid-casual')
    self.assertIn('0:17', c['rationale'])
    self.assertTrue(c['rule_trace'][-1].startswith('R3'))

  def test_upgrade_button_or_coin_counter_alone_is_not_hybrid(self):
    rec = mock_record(ui_only_elements=['MOCK nút nâng cấp', 'MOCK bộ đếm xu', 'MOCK Level 12'],
                      meta_systems=[{'system': 'shop', 'interaction': 'ui_only', 'affects_core_gameplay': 'unknown',
                                     'start_s': 3, 'end_s': 4, 'note': 'MOCK'}])
    c = rules.classify(rec)
    self.assertNotEqual(c['game_type'], 'Hybrid-casual')
    self.assertEqual(c['alt_class'], 'Hybrid-casual')

  def test_3_reaction_trailer_and_ad_without_gameplay_are_uncertain(self):
    for ft, gp in (('reaction', 'observed'), ('trailer', 'absent'), ('non_game', 'absent'), ('ad_creative', 'absent')):
      c = rules.classify(mock_record(footage_type=ft, gameplay_presence=gp))
      self.assertEqual(c['game_type'], 'Uncertain', ft)
      self.assertTrue(c['rule_trace'][0].startswith('R0'), ft)

  def test_ad_with_real_gameplay_is_uncertain_with_seen_class_as_alt(self):
    c = rules.classify(mock_record(footage_type='ad_creative', promotional_suspected=True))
    self.assertEqual((c['game_type'], c['confidence'], c['alt_class']), ('Uncertain', 'low', 'Hyper-casual'))
    self.assertTrue(c['rule_trace'][-1].startswith('AD'))
    self.assertTrue(any('quảng cáo' in m for m in c['missing_evidence']))

  def test_insufficient_gameplay_is_uncertain(self):
    self.assertEqual(rules.classify(mock_record(gameplay_seconds=3))['game_type'], 'Uncertain')
    self.assertEqual(rules.classify(mock_record(gameplay_presence='unclear'))['game_type'], 'Uncertain')

  def test_one_shot_level_puzzle_is_hyper_alt_casual(self):
    # Draw-a-line / cut-once level puzzles: level design without decision depth is the hyper-casual format.
    c = rules.classify(mock_record(level_goal_strategy=claim('observed', 12, 30, 'MOCK mục tiêu màn: vẽ cầu'),
                                   progression_changes_gameplay=claim('absent_in_this_video')))
    self.assertEqual((c['game_type'], c['alt_class']), ('Hyper-casual', 'Casual'))

  def test_decision_depth_is_casual(self):
    c = rules.classify(mock_record(decision_depth=claim('observed', 10, 40, 'MOCK khối đặt trước làm hẹp chỗ khối sau')))
    self.assertEqual(c['game_type'], 'Casual')
    rec = mock_record(mechanics=[{'name': 'MOCK ghép', 'start_s': 2, 'end_s': 5}, {'name': 'MOCK bom', 'start_s': 8, 'end_s': 9}],
                      mechanics_interact=claim('observed', 8, 12))
    self.assertEqual(rules.classify(rec)['game_type'], 'Casual')

  def test_conflicting_evidence_is_uncertain_with_alt_class(self):
    rec = mock_record(progression_changes_gameplay=claim('observed', 17, 23))
    rec['evidence'].append({'start_s': 1, 'end_s': 40, 'dimension': 'progression', 'status': 'absent_in_this_video', 'observation': 'MOCK'})
    c = rules.classify(rec)
    self.assertEqual(c['game_type'], 'Uncertain')
    self.assertEqual(c['alt_class'], 'Hybrid-casual')
    self.assertTrue(c['rule_trace'][-1].startswith('R2'))

  def test_hyper_like_loop_with_shop_row_is_uncertain_alt_hybrid(self):
    for dim in ('progression', 'meta_systems'):
      rec = mock_record()  # would be Hyper-casual (R5) without the row
      rec['evidence'].append({'start_s': 20, 'end_s': 25, 'dimension': dim, 'status': 'observed', 'observation': 'MOCK shop'})
      c = rules.classify(rec)
      self.assertEqual((c['game_type'], c['alt_class'], c['confidence']), ('Uncertain', 'Hybrid-casual', 'low'), dim)
      self.assertTrue(c['rule_trace'][-1].startswith('R6'), dim)
      self.assertTrue(any('chặn R5' in t and '0:20' in t for t in c['rule_trace']), dim)

  def test_casual_with_shop_row_stays_casual_alt_hybrid(self):
    rec = mock_record(decision_depth=claim('observed', 5, 30, 'MOCK bàn chơi tích luỹ'),
                      meta_systems=[{'system': 'shop', 'interaction': 'interacted', 'affects_core_gameplay': 'unknown',
                                     'start_s': 32, 'end_s': 40, 'note': 'MOCK trang trí nhà'}])
    rec['evidence'].append({'start_s': 32, 'end_s': 40, 'dimension': 'meta_systems', 'status': 'observed', 'observation': 'MOCK trang trí'})
    c = rules.classify(rec)
    self.assertEqual((c['game_type'], c['alt_class']), ('Casual', 'Hybrid-casual'))
    self.assertTrue(c['rule_trace'][-1].startswith('R4'))

  def test_ui_only_progression_row_does_not_block_hyper(self):
    # Seen in the real PoC: a level-complete screen / map progress bar logged as a progression row while
    # the model explicitly judged that nothing changes later gameplay. That is level flow, not a contradiction.
    rec = mock_record(progression_changes_gameplay=claim('absent_in_this_video'))
    rec['evidence'].append({'start_s': 20, 'end_s': 25, 'dimension': 'progression', 'status': 'observed', 'observation': 'MOCK màn hình qua màn'})
    c = rules.classify(rec)
    self.assertEqual((c['game_type'], c['alt_class']), ('Hyper-casual', 'Hybrid-casual'))
    self.assertTrue(c['rule_trace'][-1].startswith('R5'))
    self.assertTrue(any('UI' in t for t in c['rule_trace']))

  def test_progression_row_without_explicit_judgement_still_blocks_hyper(self):
    rec = mock_record(progression_changes_gameplay=claim('unknown'))
    rec['evidence'].append({'start_s': 20, 'end_s': 25, 'dimension': 'progression', 'status': 'observed', 'observation': 'MOCK mua nâng cấp'})
    self.assertNotEqual(rules.classify(rec)['game_type'], 'Hyper-casual')

  def test_retries_of_one_action_count_as_one_mechanic(self):
    mech = [{'name': 'MOCK vẽ đường', 'start_s': 0, 'end_s': 4}, {'name': 'MOCK vẽ lại', 'start_s': 5, 'end_s': 9}]
    c = rules.classify(mock_record(mechanics=mech, mechanics_interact=claim('absent_in_this_video')))
    self.assertEqual(c['game_type'], 'Hyper-casual')

  def test_casual_can_reach_high_confidence(self):
    mech = [{'name': 'MOCK ghép', 'start_s': 2, 'end_s': 5}, {'name': 'MOCK bom', 'start_s': 8, 'end_s': 9}]
    rec = mock_record(mechanics=mech, decision_depth=claim('observed', 5, 30))
    c = rules.classify(rec)
    self.assertEqual((c['game_type'], c['confidence']), ('Casual', 'high'))
    self.assertEqual(rules.classify(rec, limited_footage=True)['confidence'], 'medium')
    self.assertNotEqual(rules.classify(mock_record(mechanics=mech, decision_depth=claim('observed', 5, 30),
                                                   gameplay_seconds=15))['confidence'], 'high')

  def test_hyper_never_fires_with_inferred_progression_or_meta_row(self):
    for dim in ('progression', 'meta_systems'):
      rec = mock_record()
      rec['evidence'].append({'start_s': 20, 'end_s': 25, 'dimension': dim, 'status': 'inferred', 'observation': 'MOCK'})
      c = rules.classify(rec)
      self.assertNotEqual(c['game_type'], 'Hyper-casual', dim)
      self.assertEqual(c['alt_class'], 'Hybrid-casual', dim)

  def test_confidence_from_evidence_sufficiency(self):
    rec = mock_record(progression_changes_gameplay=claim('observed', 17, 23))
    rec['evidence'].append({'start_s': 17, 'end_s': 23, 'dimension': 'progression', 'status': 'observed', 'observation': 'MOCK'})
    self.assertEqual(rules.classify(rec)['game_type'], 'Hybrid-casual')
    self.assertEqual(rules.classify(rec)['confidence'], 'high')
    self.assertEqual(rules.classify(rec, limited_footage=True)['confidence'], 'medium')
    self.assertEqual(set(rules.classify(rec)), {'game_type', 'confidence', 'alt_class', 'rationale', 'missing_evidence', 'rule_trace', 'video_kind', 'kind_rule', 'kind_reason'})


class VideoKindTests(unittest.TestCase):
  def kind(self, **over):
    return rules.classify(mock_record(**over))['video_kind']

  def test_gameplay_short_without_person(self):
    self.assertEqual(self.kind(), 'gameplay')
    self.assertEqual(self.kind(creator_presence='voice_only'), 'gameplay')
    self.assertEqual(self.kind(footage_type='livestream'), 'gameplay')  # clip cut from a stream, no face

  def test_person_on_camera_or_reaction_is_creator(self):
    self.assertEqual(self.kind(creator_presence='on_camera'), 'creator')
    self.assertEqual(self.kind(footage_type='reaction', creator_presence='none'), 'creator')

  def test_ad_creative_is_ad_even_with_a_person(self):
    self.assertEqual(self.kind(footage_type='ad_creative', creator_presence='on_camera'), 'ad')

  def test_not_a_casual_game_video_is_other(self):
    self.assertEqual(self.kind(footage_type='non_game', gameplay_presence='absent'), 'other')   # toy / magic trick
    self.assertEqual(self.kind(game_scope='no_game'), 'other')
    self.assertEqual(self.kind(game_scope='core', creator_presence='on_camera'), 'other')       # Minecraft / PUBG
    self.assertEqual(self.kind(footage_type='trailer'), 'other')
    self.assertEqual(self.kind(gameplay_presence='absent'), 'other')
    self.assertEqual(self.kind(game_scope='unclear'), 'gameplay')  # unclear scope does not hide the video

  def test_every_kind_rule_has_a_reason(self):
    self.assertEqual({r for r, _, _ in rules.KIND_RULES}, set(rules.KIND_REASON_VI))
    self.assertTrue({k for _, _, k in rules.KIND_RULES} <= set(sc.VIDEO_KINDS))


# ------------------------------------------------------------------ validator
class ValidateTests(unittest.TestCase):
  def test_valid_record_passes(self):
    self.assertEqual(val.validate(mock_record(), [[0, 45]]), [])

  def test_out_of_range_timestamps_rejected_with_tolerance(self):
    rec = mock_record()
    rec['evidence'][1].update(start_s=40, end_s=46)
    self.assertEqual(val.validate(rec, [[0, 45]]), [])          # within ±2 s
    rec['evidence'][1].update(end_s=60)
    errs = val.validate(rec, [[0, 45]])
    self.assertTrue(errs and 'ngoài' in errs[0])
    rec = mock_record()
    rec['signals']['repetitive_loop'] = claim('observed', 100, 120)
    self.assertTrue(val.validate(rec, [[0, 45]]))
    self.assertEqual(val.validate(rec, [[0, 45], [90, 130]]), [])  # second window

  def test_span_across_unwatched_gap_rejected(self):
    wins = [[0, 180], [1740, 1860]]
    rec = mock_record()
    rec['evidence'][1].update(start_s=170, end_s=1750)  # both ends watched, the middle was not
    errs = val.validate(rec, wins)
    self.assertTrue(errs and 'vắt qua' in errs[0])
    rec['evidence'][1].update(start_s=1745, end_s=1760)
    self.assertEqual(val.validate(rec, wins), [])
    rec = mock_record()
    rec['evidence'][0].update(start_s=100, end_s=1800)
    self.assertTrue(val.validate(rec, wins))

  def test_structural_errors(self):
    rec = mock_record()
    rec['evidence'][0].update(start_s=9, end_s=3)
    self.assertTrue(any('end_s' in e for e in val.validate(rec, [[0, 45]])))
    self.assertTrue(val.validate(mock_record(footage_type='movie'), [[0, 45]]))
    self.assertTrue(val.validate(mock_record(creator_presence='maybe'), [[0, 45]]))
    self.assertTrue(val.validate(mock_record(game_scope='console'), [[0, 45]]))
    rec = mock_record()
    del rec['creator_presence']
    self.assertTrue(val.validate(rec, [[0, 45]]))
    rec = mock_record(progression_changes_gameplay=claim('observed'))  # observed but no times
    self.assertTrue(val.validate(rec, [[0, 45]]))
    self.assertTrue(val.validate('not json', [[0, 45]]))
    self.assertIn('0–45 s', val.strict_note(['x'], [[0, 45]]))


# ------------------------------------------------------------------ Gemini client
class FakeResp:
  def __init__(self, body=b'{}', status=200, headers=None):
    self.status, self._body, self.headers = status, body, _Headers(headers or {})

  def read(self, n=-1):
    return self._body

  def __enter__(self):
    return self

  def __exit__(self, *a):
    return False


class _Headers(dict):
  def items(self):
    return super().items()


def http_error(code, body):
  return urllib.error.HTTPError('https://generativelanguage.googleapis.com/v1beta/x', code, 'err', {},
                                io.BytesIO(json.dumps(body).encode()))


def ok_generate(obj, usage=None):
  return FakeResp(json.dumps({'candidates': [{'content': {'parts': [{'text': json.dumps(obj)}]}}],
                              'usageMetadata': usage or {'promptTokenCount': 1200, 'candidatesTokenCount': 300, 'totalTokenCount': 1500}}).encode())


def q429(quota_id, delay='7s', msg='Quota exceeded'):
  return http_error(429, {'error': {'code': 429, 'status': 'RESOURCE_EXHAUSTED', 'message': msg, 'details': [
    {'@type': 'type.googleapis.com/google.rpc.QuotaFailure', 'violations': [{'quotaId': quota_id}]},
    {'@type': 'type.googleapis.com/google.rpc.RetryInfo', 'retryDelay': delay}]}})


class Opener:
  """MOCK urlopen: pops scripted responses, records Request objects."""
  def __init__(self, script):
    self.script, self.reqs = list(script), []

  def __call__(self, req, timeout=None):
    self.reqs.append(req)
    item = self.script.pop(0)
    if isinstance(item, BaseException):
      raise item
    return item


def make_client(script, **kw):
  op = Opener(script)
  sleeps, logs = [], []
  c = gemini.Client(FAKE_KEY, urlopen=op, sleep=sleeps.append, clock=lambda: 0.0, log=logs.append, **kw)
  return c, op, sleeps, logs


class GeminiTests(unittest.TestCase):
  def test_key_only_in_header_never_in_url(self):
    c, op, _, _ = make_client([ok_generate({'a': 1})])
    obj, usage = c.generate('gemini-x', [gemini.video_part('https://www.youtube.com/watch?v=abc', 0, 180)], {'type': 'OBJECT'})
    self.assertEqual(obj, {'a': 1})
    req = op.reqs[0]
    self.assertNotIn(FAKE_KEY, req.full_url)
    self.assertNotIn('key=', req.full_url)
    self.assertEqual(req.get_header('X-goog-api-key'), FAKE_KEY)
    body = json.loads(req.data)
    self.assertEqual(body['generationConfig']['responseMimeType'], 'application/json')
    self.assertEqual(body['generationConfig']['mediaResolution'], 'MEDIA_RESOLUTION_LOW')
    part = body['contents'][0]['parts'][0]
    self.assertEqual(part['video_metadata'], {'start_offset': '0s', 'end_offset': '180s'})
    self.assertEqual(c.usage['promptTokenCount'], 1200)

  def test_429_per_minute_retries_after_retry_delay(self):
    c, op, sleeps, _ = make_client([q429('GenerateRequestsPerMinutePerProjectPerModel-FreeTier', '7s'), ok_generate({'ok': True})])
    obj, _ = c.generate('m', [{'text': 'x'}])
    self.assertEqual(obj, {'ok': True})
    self.assertEqual(len(op.reqs), 2)
    self.assertGreaterEqual(sleeps[0], 7)

  def test_429_per_day_stops_immediately(self):
    c, op, sleeps, _ = make_client([q429('GenerateRequestsPerDayPerProjectPerModel-FreeTier', '30s')])
    with self.assertRaises(gemini.DailyQuotaExhausted):
      c.generate('m', [{'text': 'x'}])
    self.assertEqual((len(op.reqs), sleeps), (1, []))
    e = gemini.map_http_error(429, json.dumps({'error': {'message': 'You exceeded your quota per day'}}).encode())
    self.assertIsInstance(e, gemini.DailyQuotaExhausted)

  def test_5xx_bounded_backoff(self):
    c, op, sleeps, _ = make_client([http_error(503, {'error': {'message': 'overloaded'}})] * 3)
    with self.assertRaises(gemini.RetryableError):
      c.generate('m', [{'text': 'x'}])
    self.assertEqual(len(op.reqs), 3)
    self.assertEqual(len(sleeps), 2)
    self.assertLess(sleeps[0], sleeps[1])
    c, op, _, _ = make_client([socket.timeout('timed out'), ok_generate({'ok': 1})])
    self.assertEqual(c.generate('m', [{'text': 'x'}])[0], {'ok': 1})

  def test_error_mapping(self):
    m = gemini.map_http_error
    self.assertIsInstance(m(400, b'{"error":{"message":"The video is private and cannot be accessed."}}'), gemini.MediaBlocked)
    self.assertIsInstance(m(403, b'{"error":{"message":"YouTube video is unavailable"}}'), gemini.MediaBlocked)
    self.assertIsInstance(m(404, b'{"error":{"message":"models/foo is not found for API version v1beta"}}'), gemini.RequestFailed)
    self.assertIsInstance(m(400, b'{"error":{"message":"API key not valid. Please pass a valid API key."}}'), gemini.AuthError)
    self.assertIsInstance(m(400, b'{"error":{"message":"Invalid JSON payload received."}}'), gemini.RequestFailed)
    self.assertNotIsInstance(m(400, b'{"error":{"message":"Invalid JSON payload received."}}'), gemini.MediaBlocked)

  def test_key_never_leaks_in_exceptions_or_logs(self):
    leak = {'error': {'code': 400, 'message': 'bad request for key=%s and url https://x?key=%s' % (FAKE_KEY, FAKE_KEY)}}
    c, _, _, logs = make_client([http_error(400, leak)])
    with self.assertRaises(gemini.GeminiError) as cm:
      c.generate('m', [{'text': 'x'}])
    self.assertNotIn(FAKE_KEY, str(cm.exception))
    c, _, _, logs = make_client([urllib.error.URLError('dns fail ' + FAKE_KEY)] * 3)
    with self.assertRaises(gemini.RetryableError) as cm:
      c.generate('m', [{'text': 'x'}])
    self.assertNotIn(FAKE_KEY, str(cm.exception))
    self.assertTrue(logs)
    self.assertFalse(any(FAKE_KEY in line for line in logs))
    self.assertNotIn(FAKE_KEY, gemini.redact('x ' + FAKE_KEY))
    self.assertNotIn('AIzaSyOTHERKEY_aaaaaaaaaaaaaaaaaaaa', gemini.redact('AIzaSyOTHERKEY_aaaaaaaaaaaaaaaaaaaa'))

  def test_load_api_key_order(self):
    with tempfile.TemporaryDirectory() as tmp:
      f = Path(tmp) / 'k'
      f.write_text(' FILEKEY \n')
      self.assertEqual(gemini.load_api_key({'GEMINI_API_KEY': 'ENVKEY'}, f), 'ENVKEY')
      self.assertEqual(gemini.load_api_key({}, f), 'FILEKEY')
      self.assertEqual(gemini.load_api_key({}, Path(tmp) / 'missing'), '')

  def test_resumable_upload_and_foreign_host_refused(self):
    with tempfile.TemporaryDirectory() as tmp:
      p = Path(tmp) / 'v.mp4'
      p.write_bytes(b'MOCKVIDEO')
      up = 'https://generativelanguage.googleapis.com/upload/v1beta/files?upload_id=abc'
      c, op, _, _ = make_client([FakeResp(headers={'X-Goog-Upload-URL': up}),
                                 FakeResp(json.dumps({'file': {'name': 'files/1', 'uri': 'u'}}).encode())])
      self.assertEqual(c.upload_file(p)['name'], 'files/1')
      self.assertEqual(op.reqs[0].get_header('X-goog-upload-command'), 'start')
      self.assertEqual(op.reqs[1].get_header('X-goog-upload-command'), 'upload, finalize')
      self.assertTrue(all(FAKE_KEY not in r.full_url for r in op.reqs))
      c, op, _, _ = make_client([FakeResp(headers={'X-Goog-Upload-URL': 'https://evil.example/upload'})])
      with self.assertRaises(gemini.RequestFailed):
        c.upload_file(p)
      self.assertEqual(len(op.reqs), 1)

  def test_redirects_are_refused_and_key_stays_on_api_host(self):
    seen = []

    class FakeHTTPS(urllib.request.HTTPSHandler):  # MOCK transport: API host answers 302 to another host
      def https_open(self, req):
        seen.append((req.full_url, req.get_header('X-goog-api-key')))
        hdrs = email.message.Message()
        hdrs['Location'] = 'https://evil.example/steal'
        resp = urllib.response.addinfourl(io.BytesIO(b''), hdrs, req.full_url, code=302)
        resp.msg = 'Found'
        return resp
    c = gemini.Client(FAKE_KEY, urlopen=gemini.build_opener(FakeHTTPS).open, sleep=lambda s: None, clock=lambda: 0.0)
    with self.assertRaises(gemini.RequestFailed):
      c.generate('m', [{'text': 'x'}])
    self.assertEqual(len(seen), 1)
    self.assertTrue(seen[0][0].startswith('https://generativelanguage.googleapis.com/'))
    self.assertNotIn(FAKE_KEY, str(seen[0][0]))

  def test_https_required_for_every_request(self):
    c, op, _, _ = make_client([])
    for url in ('http://generativelanguage.googleapis.com/upload/v1beta/files?id=1',
                'https://generativelanguage.googleapis.com.evil.example/x'):
      with self.assertRaises(gemini.RequestFailed):
        c._send_once('POST', url, body=b'x')
    self.assertEqual(op.reqs, [])
    with self.assertRaises(gemini.RequestFailed):
      gemini.Client(FAKE_KEY, base='http://generativelanguage.googleapis.com', urlopen=Opener([])).list_models()

  def test_list_models_and_find(self):
    c, _, _, _ = make_client([FakeResp(json.dumps({'models': [
      {'name': 'models/gemini-flash-lite-latest', 'supportedGenerationMethods': ['generateContent']},
      {'name': 'models/embed', 'supportedGenerationMethods': ['embedContent']}]}).encode())])
    models = c.list_models()
    self.assertTrue(c.find_model('gemini-flash-lite-latest', models))
    self.assertIsNone(c.find_model('embed', models))
    self.assertIsNone(c.find_model('gemini-9', models))


# ------------------------------------------------------------------ media
class MediaTests(unittest.TestCase):
  def test_windows_policy(self):
    self.assertEqual(media.plan_windows(45), ([[0, 45]], False))
    self.assertEqual(media.plan_windows(10), ([[0, 10]], True))
    self.assertEqual(media.plan_windows(600), ([[0, 600]], False))
    self.assertEqual(media.plan_windows(7066), ([[0, 180], [3473, 3593]], True))
    wins, limited = media.plan_windows(500, max_total=300)
    self.assertTrue(limited)
    self.assertLessEqual(sum(e - s for s, e in wins), 300)
    self.assertEqual(media.plan_windows(None), ([[0, 180]], True))

  def test_chzzk_clip_blocked(self):
    v = {'id': 'chzzk-1', 'platform': 'chzzk', 'url': 'https://chzzk.naver.com/clips/abc123'}
    with self.assertRaises(gemini.MediaBlocked) as cm:
      media.check_downloadable(v, env={})
    self.assertEqual(cm.exception.reason, 'CHZZK clip không hỗ trợ tải')

  def test_missing_binaries_blocked(self):
    v = {'id': 'bilibili-1', 'platform': 'bilibili', 'url': 'https://www.bilibili.com/video/BV1'}
    with mock.patch.object(media.shutil, 'which', return_value=None):
      with self.assertRaises(gemini.MediaBlocked) as cm:
        media.check_downloadable(v, env={})
    self.assertIn('yt-dlp', cm.exception.reason)

  def test_subprocesses_never_inherit_api_keys(self):
    envs = []

    def fake_run(cmd, **kw):  # MOCK yt-dlp / ffmpeg
      envs.append(kw.get('env'))
      if 'yt-dlp' in cmd[0]:
        Path(cmd[cmd.index('-o') + 1].replace('%(ext)s', 'mp4')).write_bytes(b'MOCK')
        return subprocess.CompletedProcess(cmd, 0, '', '')
      if cmd[-1] == 'pipe:1':
        return subprocess.CompletedProcess(cmd, 0, bytes(72), b'')
      Path(cmd[-1]).write_bytes(b'MOCK')
      return subprocess.CompletedProcess(cmd, 0, '', '')
    secrets = {'GEMINI_API_KEY': FAKE_KEY, 'SCOUT_YOUTUBE_API_KEY': 'YT_SECRET_MOCK', 'PATH': os.environ.get('PATH', '')}
    v = {'id': 'bilibili-1', 'platform': 'bilibili', 'url': 'https://www.bilibili.com/video/BV1', 'duration_seconds': 30}
    with tempfile.TemporaryDirectory() as root, mock.patch.dict(os.environ, secrets):
      bins = Path(root) / 'bin'
      bins.mkdir()
      for n in ('yt-dlp', 'ffmpeg'):
        (bins / n).write_text('#!/bin/sh\n')
        (bins / n).chmod(0o755)
      env = {'SCOUT_YTDLP': str(bins / 'yt-dlp'), 'SCOUT_FFMPEG': str(bins / 'ffmpeg')}
      with media.local_media(v, [[0, 30]], env=env, run=fake_run, tmp_root=root):
        pass
      dedup.dhash_image(b'IMG', str(bins / 'ffmpeg'), run=fake_run)
    self.assertEqual(len(envs), 3)
    for e in envs:
      self.assertIsNotNone(e)
      self.assertNotIn('GEMINI_API_KEY', e)
      self.assertNotIn('SCOUT_YOUTUBE_API_KEY', e)
      self.assertNotIn(FAKE_KEY, json.dumps(e))
      self.assertIn('PATH', e)

  def test_local_media_trims_and_always_cleans_up(self):
    v = {'id': 'bilibili-1', 'platform': 'bilibili', 'url': 'https://www.bilibili.com/video/BV1', 'duration_seconds': 900}
    cmds = []

    def fake_run(cmd, **kw):  # MOCK yt-dlp / ffmpeg
      cmds.append(cmd)
      if 'yt-dlp' in cmd[0]:
        Path(cmd[cmd.index('-o') + 1].replace('%(ext)s', 'mp4')).write_bytes(b'MOCKSRC')
      else:
        Path(cmd[-1]).write_bytes(b'MOCKTRIM')
      return subprocess.CompletedProcess(cmd, 0, '', '')
    with tempfile.TemporaryDirectory() as root:
      bins = Path(root) / 'bin'
      bins.mkdir()
      for n in ('yt-dlp', 'ffmpeg'):
        (bins / n).write_text('#!/bin/sh\n')
        (bins / n).chmod(0o755)
      env = {'SCOUT_YTDLP': str(bins / 'yt-dlp'), 'SCOUT_FFMPEG': str(bins / 'ffmpeg')}
      wins, _ = media.plan_windows(900, max_total=300)
      with media.local_media(v, wins, env=env, run=fake_run, tmp_root=root) as files:
        self.assertEqual(len(files), 2)
        tmpdir = files[0][0].parent
        self.assertTrue(all(f.exists() for f, _ in files))
      self.assertFalse(tmpdir.exists())
      self.assertTrue(any('--download-sections' in c for c in cmds))
      with self.assertRaises(RuntimeError):
        with media.local_media(v, wins, env=env, run=fake_run, tmp_root=root) as files:
          tmpdir = files[0][0].parent
          raise RuntimeError('crash')
      self.assertFalse(tmpdir.exists())


# ------------------------------------------------------------------ dedup
class DedupTests(unittest.TestCase):
  def test_title_normalisation_and_duplicate_rules(self):
    self.assertEqual(dedup.normalize_title('Satisfying Run 3D!! 😱 #shorts #game'), dedup.normalize_title('satisfying   run 3d'))
    a = dedup.fingerprint({'title': 'Satisfying Run 3D!! 😱 #shorts', 'duration_seconds': 30})
    b = dedup.fingerprint({'title': 'satisfying run 3d', 'duration_seconds': 31})
    self.assertEqual(dedup.find_duplicate('b', b, {'a': a}), ('a', 'title'))
    c = dedup.fingerprint({'title': 'satisfying run 3d', 'duration_seconds': 40})
    self.assertEqual(dedup.find_duplicate('c', c, {'a': a}), (None, None))

  def test_dhash_rule(self):
    gray = bytes(range(72))
    h = dedup.dhash_from_gray(gray)
    self.assertEqual(dedup.hamming(h, h ^ 0b1011), 3)
    a = {'title_norm': 'x', 'duration': 30, 'dhash': '%016x' % h}
    b = {'title_norm': 'totally different', 'duration': 29, 'dhash': '%016x' % (h ^ 0b1111)}
    self.assertEqual(dedup.find_duplicate('b', b, {'a': a}), ('a', 'dhash'))
    b['dhash'] = '%016x' % (h ^ 0b11111)
    self.assertEqual(dedup.find_duplicate('b', b, {'a': a}), (None, None))
    fake = lambda cmd, **kw: subprocess.CompletedProcess(cmd, 0, gray, b'')  # noqa: E731 - MOCK ffmpeg
    self.assertEqual(dedup.dhash_image(b'IMG', '/bin/ffmpeg', run=fake), h)
    self.assertIsNone(dedup.dhash_image(b'IMG', None))

  def test_cache_and_retry_decisions(self):
    key = dedup.cache_key('v', 'm', PROMPT_VERSION, CLASSIFIER_VERSION)
    d = dedup.decide
    self.assertEqual(d(None, key, NOW), 'run')
    self.assertEqual(d({'status': 'completed', 'cache_key': key}, key, NOW), 'cached')
    self.assertEqual(d({'status': 'completed', 'cache_key': key}, key, NOW, force=True), 'run')
    self.assertEqual(d({'status': 'completed', 'cache_key': 'v|m2|%s|%s' % (PROMPT_VERSION, CLASSIFIER_VERSION)}, key, NOW), 'run')
    self.assertEqual(d({'status': 'completed', 'cache_key': 'v|m|%s|0.9' % PROMPT_VERSION}, key, NOW, has_record=True), 'reclassify')
    blocked = {'status': 'blocked', 'cache_key': key, 'last_attempt_at': (NOW - timedelta(hours=3)).isoformat()}
    self.assertEqual(d(blocked, key, NOW), 'skip_blocked')
    blocked['last_attempt_at'] = (NOW - timedelta(hours=21)).isoformat()  # next daily cron, even if it fires early
    self.assertEqual(d(blocked, key, NOW), 'run')
    blocked['last_attempt_at'] = (NOW - timedelta(hours=19)).isoformat()
    self.assertEqual(d(blocked, key, NOW), 'skip_blocked')
    self.assertEqual(d({'status': 'failed', 'cache_key': key, 'attempts': 2}, key, NOW), 'run')
    self.assertEqual(d({'status': 'failed', 'cache_key': key, 'attempts': 3}, key, NOW), 'skip_failed')


# ------------------------------------------------------------------ analyzer end-to-end (MOCK client)
class AnalyzerTests(unittest.TestCase):
  def setUp(self):
    self._tmp = tempfile.TemporaryDirectory()
    self.tmp = self._tmp.name

  def tearDown(self):
    self._tmp.cleanup()

  def test_candidate_selection_mirrors_rank_default(self):
    vids = [
      mock_video('yt-week_big_01', 9000, hours=24 * 5),
      mock_video('yt-day_small_1', 10, hours=3),
      mock_video('yt-month_huge1', 99999, hours=24 * 20),
      mock_video('yt-nogenre_001', 50000, hours=2, genres=()),
      mock_video('soop-1', 70000, platform='soop', hours=2),
      mock_video('yt-too_old_001', 80000, hours=24 * 40),
      mock_video('yt-week_tie_01', 9000, hours=24 * 1),
      mock_video('yt-week_long01', 95000, hours=24 * 2, dur=600),  # long video: hidden by default, never analysed
    ]
    for i in range(3):
      vids.append(mock_video('yt-week_fill_%d' % i, 5000 - i, hours=24 * 6))
    st = mock_state(vids)
    got = [(v['id'], g) for v, g in analyzer.select_candidates(st, NOW, top_n=3)]
    self.assertEqual(got, [('yt-week_tie_01', '7d'), ('yt-week_big_01', '7d'), ('yt-week_fill_0', '7d'),
                           ('yt-day_small_1', '24h'), ('yt-month_huge1', '30d')])
    # stale scan (> 2 days): windows count back from updated_at
    st['updated_at'] = iso_ago(days=30)
    ids = [v['id'] for v, _ in analyzer.select_candidates(st, NOW, top_n=3)]
    self.assertIn('yt-too_old_001', ids)

  def test_full_run_writes_contract_files_then_cache_hits_make_zero_calls(self):
    st = mock_state([mock_video('yt-aaaaaaaaaa1', 500), mock_video('yt-bbbbbbbbbb2', 400)])
    client = FakeClient()
    code, out = run_main(self.tmp, ['--max-calls', '10'], client, st)
    self.assertEqual(code, 0)
    self.assertEqual(len(client.calls), 2)  # one call per video, nothing else
    idx, rep = load_out(self.tmp, 'index.json'), load_out(self.tmp, 'reports.json')
    self.assertEqual(idx['counts'], {'completed': 2, 'blocked': 0, 'failed': 0, 'pending': 0})
    it = idx['items']['yt-aaaaaaaaaa1']
    self.assertEqual(set(it), {'status', 'game_type', 'confidence', 'footage_type', 'video_kind', 'limited_footage',
                               'duplicate_of', 'reason', 'analyzed_at', 'attempts'})
    self.assertEqual((it['status'], it['game_type'], it['footage_type'], it['video_kind']),
                     ('completed', 'Hyper-casual', 'gameplay', 'gameplay'))
    r = rep['items']['yt-aaaaaaaaaa1']
    self.assertEqual(r['analyzed_windows'], [{'start_s': 0, 'end_s': 45}])
    self.assertNotIn('lane_a', r)
    self.assertNotIn('timeline', r)
    self.assertEqual((r['creator_presence'], r['game_scope'], r['classification']['video_kind']), ('none', 'mobile_casual', 'gameplay'))
    self.assertEqual(r['prompt_version'], PROMPT_VERSION)
    self.assertNotIn('cross', rep)
    self.assertNotIn('cross', idx)
    last = load_out(self.tmp, 'last_run.json')
    self.assertEqual((last['model_calls'], last['prompt_tokens']), (2, 200))
    self.assertIn('SCOUT analyzer', out)
    client2 = FakeClient()
    code, _ = run_main(self.tmp, [], client2, st)
    self.assertEqual((code, len(client2.calls)), (0, 0))
    self.assertEqual(load_out(self.tmp, 'last_run.json')['cache_hits'], 2)

  def test_youtube_parts_use_url_and_windows_for_long_videos(self):
    st = mock_state([mock_video('yt-longvideo01', 500, dur=3600)])
    rec = mock_record()
    rec['evidence'].append({'start_s': 1750, 'end_s': 1760, 'dimension': 'complexity', 'status': 'observed', 'observation': 'MOCK'})
    client = FakeClient([rec])
    run_main(self.tmp, [], FakeClient(), st)  # long videos are not candidates of the daily run
    self.assertFalse((Path(self.tmp) / 'out' / 'index.json').exists() and
                     'yt-longvideo01' in load_out(self.tmp, 'index.json')['items'])
    run_main(self.tmp, ['--ids', 'yt-longvideo01'], client, st)  # still possible on demand
    vparts = [p for p in client.calls[0]['parts'] if 'file_data' in p]
    self.assertEqual([p['video_metadata'] for p in vparts],
                     [{'start_offset': '0s', 'end_offset': '180s'}, {'start_offset': '1740s', 'end_offset': '1860s'}])
    self.assertEqual(vparts[0]['file_data']['file_uri'], 'https://www.youtube.com/watch?v=longvideo01')
    self.assertTrue(load_out(self.tmp, 'index.json')['items']['yt-longvideo01']['limited_footage'])

  def test_daily_quota_mid_batch_keeps_completed_and_pending(self):
    st = mock_state([mock_video('yt-v%010d' % i, 1000 - i) for i in range(4)])
    client = FakeClient([None, gemini.DailyQuotaExhausted('MOCK per day')])
    code, out = run_main(self.tmp, [], client, st)
    self.assertEqual(code, 0)
    self.assertEqual(len(client.calls), 2)
    idx = load_out(self.tmp, 'index.json')
    self.assertEqual(idx['counts'], {'completed': 1, 'blocked': 0, 'failed': 0, 'pending': 3})
    self.assertEqual(load_out(self.tmp, 'last_run.json')['stopped'], 'daily_quota')
    client2 = FakeClient()
    run_main(self.tmp, [], client2, st)
    self.assertEqual(len(client2.calls), 3)  # the 3 pending
    self.assertEqual(load_out(self.tmp, 'index.json')['counts']['completed'], 4)

  def test_per_minute_429_is_retried_end_to_end_with_real_client(self):
    st = mock_state([mock_video('yt-ratelimit01', 10)])
    models = FakeResp(json.dumps({'models': [{'name': 'models/gemini-3.8-flash',
                                              'supportedGenerationMethods': ['generateContent']}]}).encode())
    op = Opener([models, q429('GenerateRequestsPerMinutePerProjectPerModel-FreeTier', '5s'), ok_generate(mock_record())])
    sleeps = []
    client = gemini.Client(FAKE_KEY, urlopen=op, sleep=sleeps.append, clock=lambda: 0.0, log=lambda m: None)
    code, _ = run_main(self.tmp, [], client, st)
    self.assertEqual(code, 0)
    self.assertEqual(load_out(self.tmp, 'index.json')['items']['yt-ratelimit01']['status'], 'completed')
    self.assertGreaterEqual(max(sleeps), 5)
    self.assertEqual(load_out(self.tmp, 'last_run.json')['requests'], 3)

  def test_media_blocked_marks_blocked_with_reason_and_no_call(self):
    st = mock_state([mock_video('chzzk-clip1', 99, platform='chzzk', url='https://chzzk.naver.com/clips/xyz')])
    client = FakeClient()
    run_main(self.tmp, [], client, st)
    it = load_out(self.tmp, 'index.json')['items']['chzzk-clip1']
    self.assertEqual((it['status'], it['reason'], it['game_type']), ('blocked', 'CHZZK clip không hỗ trợ tải', None))
    self.assertEqual(client.calls, [])
    client2 = FakeClient()  # within 24 h: not retried
    run_main(self.tmp, [], client2, st)
    self.assertEqual(load_out(self.tmp, 'last_run.json')['this_run']['skipped_blocked'], 1)

  def test_model_blocked_video_is_blocked(self):
    st = mock_state([mock_video('yt-private0001', 10)])
    client = FakeClient([gemini.MediaBlocked('Model không đọc được video (HTTP 400: video is private)')])
    run_main(self.tmp, [], client, st)
    self.assertEqual(load_out(self.tmp, 'index.json')['items']['yt-private0001']['status'], 'blocked')

  def test_non_youtube_uploads_trimmed_files_and_deletes_them(self):
    st = mock_state([mock_video('bilibili-BV1x', 10, platform='bilibili', dur=40)])
    client = FakeClient()

    @contextlib.contextmanager
    def fake_local_media(video, windows):  # MOCK download + trim
      p = Path(self.tmp) / 'win0.mp4'
      p.write_bytes(b'MOCK')
      yield [(p, windows[0])]
    run_main(self.tmp, [], client, st, local_media=fake_local_media)
    self.assertEqual(len(client.uploaded), 1)
    self.assertEqual(client.deleted, ['files/mock1'])
    rep = load_out(self.tmp, 'reports.json')['items']['bilibili-BV1x']
    self.assertTrue(rep['source_fingerprint'].startswith('sha256:'))
    self.assertEqual(client.calls[0]['parts'][1]['file_data']['mime_type'], 'video/mp4')

  def test_invalid_record_retried_once_then_failed(self):
    bad = mock_record()
    bad['evidence'][0].update(start_s=300, end_s=320)  # outside the 0–45 s video: hallucinated
    st = mock_state([mock_video('yt-hallucinat1', 10)])
    client = FakeClient([bad, bad])
    run_main(self.tmp, [], client, st)
    self.assertEqual(len(client.calls), 2)
    self.assertIn('LẦN TRƯỚC BẢN GHI BỊ TỪ CHỐI', client.calls[1]['parts'][-1]['text'])
    it = load_out(self.tmp, 'index.json')['items']['yt-hallucinat1']
    self.assertEqual((it['status'], it['attempts']), ('failed', 1))
    self.assertIn('không hợp lệ', it['reason'])
    for n in (2, 3):
      run_main(self.tmp, [], FakeClient([bad, bad]), st)
      self.assertEqual(load_out(self.tmp, 'index.json')['items']['yt-hallucinat1']['attempts'], n)
    client4 = FakeClient()
    run_main(self.tmp, [], client4, st)
    self.assertEqual(client4.calls, [])  # 3 attempts used

  def test_resume_after_crash_keeps_completed_work(self):
    st = mock_state([mock_video('yt-crash00001', 30), mock_video('yt-crash00002', 20), mock_video('yt-crash00003', 10)])
    client = FakeClient([None, KeyboardInterrupt()])
    with self.assertRaises(KeyboardInterrupt):
      run_main(self.tmp, [], client, st)
    idx = load_out(self.tmp, 'index.json')  # valid JSON, written atomically
    self.assertEqual(idx['items']['yt-crash00001']['status'], 'completed')
    self.assertIn('yt-crash00001', load_out(self.tmp, 'reports.json')['items'])
    self.assertFalse([p for p in (Path(self.tmp) / 'out').iterdir() if p.name.endswith('.tmp')])
    client2 = FakeClient()
    run_main(self.tmp, [], client2, st)
    self.assertEqual(len(client2.calls), 2)  # only the 2 unfinished
    self.assertEqual(load_out(self.tmp, 'index.json')['counts']['completed'], 3)

  def test_recovers_when_jobs_file_is_lost(self):
    st = mock_state([mock_video('yt-recover0001', 30)])
    run_main(self.tmp, [], FakeClient(), st)
    (Path(self.tmp) / 'out' / 'jobs.json').unlink()
    client = FakeClient()
    run_main(self.tmp, [], client, st)
    self.assertEqual(client.calls, [])

  def test_reused_clip_is_deduplicated_without_api_call(self):
    st = mock_state([mock_video('yt-original001', 900, title='Satisfying Run 3D!! 😱 #shorts', dur=30),
                     mock_video('yt-reupload001', 800, title='satisfying run 3D #game #ad', dur=31)])
    client = FakeClient()
    run_main(self.tmp, [], client, st)
    self.assertEqual(len(client.calls), 1)  # the re-upload costs no call
    idx, rep = load_out(self.tmp, 'index.json'), load_out(self.tmp, 'reports.json')
    dup = idx['items']['yt-reupload001']
    self.assertEqual((dup['status'], dup['duplicate_of'], dup['game_type']), ('completed', 'yt-original001', 'Hyper-casual'))
    self.assertNotIn('yt-reupload001', rep['items'])
    self.assertEqual(load_out(self.tmp, 'last_run.json')['duplicates'], 1)

  def test_key_never_written_or_logged(self):
    leak = {'error': {'code': 400, 'message': 'Request failed for key %s' % FAKE_KEY}}
    models = FakeResp(json.dumps({'models': [{'name': 'models/gemini-3.8-flash'}]}).encode())
    client = gemini.Client(FAKE_KEY, urlopen=Opener([models, http_error(400, leak)]), sleep=lambda s: None,
                           clock=lambda: 0.0, log=lambda m: None)
    logs = []
    code, out = run_main(self.tmp, [], client, mock_state([mock_video('yt-leaktest001', 10)]), logs=logs)
    self.assertEqual(code, 0)
    self.assertEqual(load_out(self.tmp, 'index.json')['items']['yt-leaktest001']['status'], 'failed')
    blob = ''.join(p.read_text(encoding='utf-8') for p in (Path(self.tmp) / 'out').iterdir())
    self.assertNotIn(FAKE_KEY, blob)
    self.assertNotIn(FAKE_KEY, out + '\n'.join(logs))

  def test_published_files_only_hold_current_state_ids_but_cache_is_kept(self):
    a, b = mock_video('yt-keepalive01', 30, title='MOCK keep'), mock_video('yt-dropsoon001', 20, title='MOCK drop')
    run_main(self.tmp, [], FakeClient(), mock_state([a, b]))
    self.assertEqual(set(load_out(self.tmp, 'reports.json')['items']), {'yt-keepalive01', 'yt-dropsoon001'})
    c = mock_video('yt-newvideo001', 10, title='MOCK new')
    run_main(self.tmp, [], FakeClient(), mock_state([a, c]))  # b left state.json
    idx, rep = load_out(self.tmp, 'index.json'), load_out(self.tmp, 'reports.json')
    self.assertEqual(set(idx['items']), {'yt-keepalive01', 'yt-newvideo001'})
    self.assertEqual(set(rep['items']), {'yt-keepalive01', 'yt-newvideo001'})
    self.assertEqual(idx['counts']['completed'], 2)
    jobs = load_out(self.tmp, 'jobs.json')['items']
    self.assertIn('yt-dropsoon001', jobs)  # full cache keeps it
    client = FakeClient()
    run_main(self.tmp, [], client, mock_state([a, b, c]))  # b comes back: cache hit, report re-emitted
    self.assertEqual(client.calls, [])  # no video re-analysed
    self.assertEqual(load_out(self.tmp, 'last_run.json')['cache_hits'], 3)
    self.assertIn('yt-dropsoon001', load_out(self.tmp, 'reports.json')['items'])

  def test_jobs_cache_pruned_after_60_days_out_of_state(self):
    a, b = mock_video('yt-staysinst01', 30, title='MOCK a'), mock_video('yt-leavesstat1', 20, title='MOCK b')
    run_main(self.tmp, [], FakeClient(), mock_state([a, b]))
    later = NOW + timedelta(days=30)
    a = mock_video('yt-staysinst01', 30, title='MOCK a', hours=-30 * 24 + 1)  # re-published "now": still a candidate
    c = mock_video('yt-thirdvideo1', 10, title='MOCK c', hours=-30 * 24 + 1)
    st = mock_state([a, c], updated=(later - timedelta(hours=1)).isoformat())
    run_main(self.tmp, [], FakeClient(), st, now_dt=later)
    self.assertEqual(set(load_out(self.tmp, 'reports.json')['items']), {'yt-staysinst01', 'yt-thirdvideo1'})
    self.assertIn('yt-leavesstat1', load_out(self.tmp, 'jobs.json')['items'])  # 30 days: still cached
    much_later = NOW + timedelta(days=61)
    st = mock_state([a, c], updated=(much_later - timedelta(hours=1)).isoformat())
    run_main(self.tmp, [], FakeClient(), st, now_dt=much_later)
    jobs = load_out(self.tmp, 'jobs.json')['items']
    self.assertNotIn('yt-leavesstat1', jobs)
    self.assertIn('yt-staysinst01', jobs)  # in state: never pruned, however old its analysis

  def test_duplicate_keeps_its_original_emitted(self):
    o = mock_video('yt-origin00001', 30, title='MOCK same title', dur=30)
    d = mock_video('yt-dupcopy0001', 20, title='MOCK same title #ad', dur=31)
    run_main(self.tmp, [], FakeClient(), mock_state([o, d]))
    run_main(self.tmp, [], FakeClient(), mock_state([d]))  # original left state.json
    idx, rep = load_out(self.tmp, 'index.json'), load_out(self.tmp, 'reports.json')
    self.assertEqual(idx['items']['yt-dupcopy0001']['duplicate_of'], 'yt-origin00001')
    self.assertIn('yt-origin00001', idx['items'])
    self.assertIn('yt-origin00001', rep['items'])

  def test_dry_run_makes_no_network_calls(self):
    def boom(*a, **k):
      raise AssertionError('network/subprocess used in --dry-run')
    st = mock_state([mock_video('yt-dryrun00001', 10), mock_video('chzzk-9', 5, platform='chzzk', url='https://chzzk.naver.com/clips/x')])
    with mock.patch.object(urllib.request, 'urlopen', boom), mock.patch.object(urllib.request.OpenerDirector, 'open', boom), \
         mock.patch.object(socket, 'create_connection', boom), mock.patch.object(subprocess, 'run', boom), \
         mock.patch.object(gemini.Client, '__init__', boom):
      code, out = run_main(self.tmp, ['--dry-run'], None, st)
    self.assertEqual(code, 0)
    self.assertIn('yt-dryrun00001', out)
    self.assertIn('CHZZK clip không hỗ trợ tải', out)
    self.assertFalse((Path(self.tmp) / 'out' / 'index.json').exists())

  def test_missing_key_exit_codes(self):
    st = mock_state([mock_video('yt-nokey000001', 10)])
    code, out = run_main(self.tmp, ['--skip-without-key'], None, st, env_key=False)
    self.assertEqual(code, 0)
    self.assertIn('GEMINI_API_KEY', out)
    with contextlib.redirect_stderr(io.StringIO()):
      code, _ = run_main(self.tmp, [], None, st, env_key=False)
    self.assertEqual(code, 2)

  def test_unknown_model_is_a_configuration_error(self):
    with contextlib.redirect_stderr(io.StringIO()):
      code, _ = run_main(self.tmp, ['--model', 'gemini-does-not-exist'], FakeClient(), mock_state([mock_video('yt-model0000001', 1)]))
    self.assertEqual(code, 2)

  def test_ids_flag_and_max_calls(self):
    st = mock_state([mock_video('yt-ids00000001', 30), mock_video('yt-ids00000002', 20), mock_video('yt-ids00000003', 10)])
    client = FakeClient()
    run_main(self.tmp, ['--ids', 'yt-ids00000003', '--max-calls', '5'], client, st)
    self.assertEqual(list(load_out(self.tmp, 'index.json')['items']), ['yt-ids00000003'])
    client = FakeClient()
    run_main(self.tmp, ['--max-calls', '1'], client, st)
    self.assertEqual(len(client.calls), 1)
    self.assertEqual(load_out(self.tmp, 'index.json')['counts'], {'completed': 2, 'blocked': 0, 'failed': 0, 'pending': 1})


if __name__ == '__main__':
  unittest.main()
