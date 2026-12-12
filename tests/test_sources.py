import json
import pathlib
import sys
import io
import unittest
import urllib.error
from datetime import datetime
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import sources  # noqa: E402
from sources import acfun, appstore, bilibili, chzzk, douyu, huya, soop  # noqa: E402
from sources import http as shttp  # noqa: E402
from sources.common import clean_text, https_url, parse_count, parse_duration  # noqa: E402

FIXTURES = ROOT / 'tests' / 'fixtures'

VIDEO_KEYS = {
  'id': str, 'platform': str, 'region_group': str, 'title': str, 'creator': str, 'url': str,
  'thumbnail': str, 'views': int, 'views_global': int, 'duration_seconds': (int, type(None)),
  'is_short': bool, 'published_at': str, 'category': (str, type(None)), 'tags': list,
  'source_type': str, 'is_live': bool, 'sources': list, 'markets': list, 'market_ranks': dict,
  'description': str, 'likes_global': (int, type(None)), 'comments_global': (int, type(None)),
}
LIVE_KEYS = {
  'id': str, 'platform': str, 'region_group': str, 'title': str, 'streamer': str,
  'game': (str, type(None)), 'viewers': int, 'thumbnail': str, 'url': str, 'captured_at': str,
}


def load(name):
  return json.loads((FIXTURES / name).read_text(encoding='utf-8'))


def parse_iso(s):
  d = datetime.fromisoformat(s.replace('Z', '+00:00'))
  assert d.utcoffset() is not None and d.utcoffset().total_seconds() == 0, s
  return d


class Helpers(unittest.TestCase):
  def test_parse_duration(self):
    self.assertEqual(parse_duration('15:25'), 925)
    self.assertEqual(parse_duration('1:1'), 61)
    self.assertEqual(parse_duration('0:56'), 56)
    self.assertEqual(parse_duration('1:02:03'), 3723)
    self.assertEqual(parse_duration(68), 68)
    self.assertEqual(parse_duration('90'), 90)
    for bad in (None, '', 'abc', '1:x', '1:2:3:4', True):
      self.assertIsNone(parse_duration(bad))

  def test_parse_count(self):
    self.assertEqual(parse_count('12,345'), 12345)
    self.assertEqual(parse_count('1.2万'), 12000)
    self.assertEqual(parse_count('3亿'), 300_000_000)
    self.assertEqual(parse_count('1.5億'), 150_000_000)
    self.assertEqual(parse_count('2w'), 20000)
    self.assertEqual(parse_count('5484333'), 5484333)
    self.assertEqual(parse_count(42), 42)
    self.assertEqual(parse_count(4.9), 4)
    for bad in (None, '', 'n/a', True):
      self.assertIsNone(parse_count(bad))

  def test_clean_text_and_https(self):
    self.assertEqual(clean_text('<em class="keyword">休闲</em>手游 &amp; 小游戏'), '休闲手游 & 小游戏')
    self.assertEqual(https_url('//i0.hdslb.com/x.jpg'), 'https://i0.hdslb.com/x.jpg')
    self.assertEqual(https_url('http://a.b/c'), 'https://a.b/c')
    self.assertEqual(https_url(None), '')


class Registry(unittest.TestCase):
  def test_registry_shape(self):
    self.assertEqual(set(sources.ALL), {'bilibili', 'acfun', 'chzzk', 'chzzk_live', 'soop', 'huya', 'douyu'})
    for name, src in sources.ALL.items():
      self.assertIn(src.KIND, ('video', 'live'), name)
      self.assertIsInstance(src.PLATFORM, str)
      self.assertTrue(callable(src.fetch) and callable(src.parse), name)
    self.assertEqual({k for k, v in sources.ALL.items() if v.KIND == 'video'}, {'bilibili', 'acfun', 'chzzk'})
    self.assertEqual(sources.ALL['chzzk_live'].PLATFORM, 'chzzk')


class SourceCase(unittest.TestCase):
  def check_videos(self, items, platform, region, market):
    self.assertGreater(len(items), 0)
    ids = [i['id'] for i in items]
    self.assertEqual(len(ids), len(set(ids)))
    for it in items:
      for k, t in VIDEO_KEYS.items():
        self.assertIn(k, it)
        self.assertIsInstance(it[k], t, k)
      self.assertTrue(it['id'].startswith(platform + '-'))
      self.assertEqual(it['platform'], platform)
      self.assertEqual(it['region_group'], region)
      self.assertEqual(it['markets'], [market])
      self.assertTrue(it['title'])
      self.assertNotIn('<', it['title'])
      self.assertGreater(it['views'], 0)
      self.assertEqual(it['views'], it['views_global'])
      self.assertTrue(it['thumbnail'].startswith('https://'), it['thumbnail'])
      self.assertTrue(it['url'].startswith('https://'))
      self.assertEqual(it['is_short'], it['duration_seconds'] is not None and it['duration_seconds'] <= 180)
      self.assertFalse(it['is_live'])
      self.assertEqual(it['source_type'], 'video')
      self.assertEqual(len(it['sources']), 1)
      parse_iso(it['published_at'])
      self.assertNotIn('genres', it)

  def check_lives(self, items, platform, region):
    self.assertGreater(len(items), 0)
    ids = [i['id'] for i in items]
    self.assertEqual(len(ids), len(set(ids)))
    for it in items:
      for k, t in LIVE_KEYS.items():
        self.assertIn(k, it)
        self.assertIsInstance(it[k], t, k)
      self.assertTrue(it['id'].startswith(platform + '-live-'))
      self.assertEqual(it['platform'], platform)
      self.assertEqual(it['region_group'], region)
      self.assertTrue(it['title'])
      self.assertGreater(it['viewers'], 0)
      self.assertTrue(it['thumbnail'].startswith('https://'), it['thumbnail'])
      self.assertTrue(it['url'].startswith('https://'))
      parse_iso(it['captured_at'])


class BilibiliTest(SourceCase):
  def test_fixture(self):
    items = bilibili.parse(load('bilibili_search.json'))
    self.check_videos(items, 'bilibili', 'cn', 'CN')
    first = items[0]
    self.assertEqual(first['id'], 'bilibili-BV1Yh41127iV')
    self.assertEqual(first['url'], 'https://www.bilibili.com/video/BV1Yh41127iV')
    self.assertEqual(first['duration_seconds'], 925)
    self.assertEqual(first['category'], '手机游戏')
    self.assertIn('休闲', first['tags'])
    self.assertEqual(first['sources'], ['Bilibili search'])

  def test_html_stripped_and_age_filter(self):
    payload = load('bilibili_search.json')
    payload['data']['result'][0]['title'] = '<em class="keyword">休闲</em>手游&quot;合集&quot;'
    items = bilibili.parse(payload)
    self.assertEqual(items[0]['title'], '休闲手游"合集"')
    self.assertEqual(bilibili.parse(payload, max_age_days=30), [])  # fixture pubdates are old

  def test_error_code_raises(self):
    with self.assertRaises(RuntimeError) as cm:
      bilibili.parse({'code': -412, 'message': '请求被拦截', 'data': None})
    self.assertIn('-412', str(cm.exception))

  def test_search_url(self):
    url = bilibili.search_url('小游戏', pubtime_days=30, now=1_800_000_000)
    self.assertIn('pubtime_begin_s=1797408000', url)
    self.assertIn('pubtime_end_s=1800000000', url)
    self.assertIn('order=click', url)

  def test_412_retry_drops_pubtime(self):
    ok = load('bilibili_search.json')
    err = urllib.error.HTTPError('u', 412, 'Precondition Failed', {}, io.BytesIO(b''))
    self.addCleanup(err.close)
    with mock.patch.object(shttp, 'get_json', side_effect=[err, ok]) as gj, mock.patch('time.sleep'):
      self.assertIs(bilibili._search('小游戏', 30, True, 5, 0), ok)
    self.assertIn('pubtime_begin_s', gj.call_args_list[0].args[0])
    self.assertNotIn('pubtime_begin_s', gj.call_args_list[1].args[0])
    with mock.patch.object(shttp, 'get_json', side_effect=[err, err]), mock.patch('time.sleep'):
      with self.assertRaises(RuntimeError) as cm:
        bilibili._search('小游戏', 30, True, 5, 0)
    self.assertIn('412', str(cm.exception))

  def test_cookie_injection(self):
    shttp.set_cookie('scout_test', 'x', '.example.test')
    self.assertTrue(shttp.has_cookie('scout_test', 'example.test'))
    shttp.COOKIES.clear('.example.test')


class AcfunTest(SourceCase):
  def test_fixture(self):
    items = acfun.parse(load('acfun_rank.json'))
    self.check_videos(items, 'acfun', 'cn', 'CN')
    first = items[0]
    self.assertEqual(first['id'], 'acfun-ac49076973')
    self.assertEqual(first['url'], 'https://www.acfun.cn/v/ac49076973')
    self.assertEqual(first['duration_seconds'], 595)
    self.assertEqual(first['creator'], '老绅')
    self.assertEqual(first['category'], '主机单机')
    self.assertEqual(first['sources'], ['AcFun ranking'])


class ChzzkTest(SourceCase):
  def test_videos_fixture(self):
    items = chzzk.parse(load('chzzk_videos.json'))
    self.check_videos(items, 'chzzk', 'kr', 'KR')
    self.assertEqual(len(items), 7)  # 3 zero-view rows dropped
    first = items[0]
    self.assertEqual(first['id'], 'chzzk-5242545')
    self.assertEqual(first['url'], 'https://chzzk.naver.com/video/5242545')
    self.assertEqual(first['creator'], 'hoding34')
    self.assertEqual(first['duration_seconds'], 68)
    self.assertTrue(first['is_short'])
    # publishDate '2025-01-11 04:18:50' KST == 2025-01-10 19:18:50 UTC
    self.assertEqual(first['published_at'], '2025-01-10T19:18:50+00:00')

  def test_lives_fixture(self):
    items = sources.ALL['chzzk_live'].parse(load('chzzk_lives.json'))
    self.check_lives(items, 'chzzk', 'kr')
    first = items[0]
    self.assertEqual(first['id'], 'chzzk-live-22722616')
    self.assertEqual(first['url'], 'https://chzzk.naver.com/live/8803cee946a9e610a76fbdee98d98c61')
    self.assertNotIn('{type}', first['thumbnail'])
    self.assertIn('image_480', first['thumbnail'])
    self.assertEqual(first['viewers'], 16769)


class SoopTest(SourceCase):
  def test_fixture(self):
    items = soop.parse(load('soop_lives.json'))
    self.check_lives(items, 'soop', 'kr')
    first = items[0]
    self.assertEqual(first['id'], 'soop-live-299260677')
    self.assertEqual(first['url'], 'https://play.sooplive.co.kr/0921388683/299260677')
    self.assertEqual(first['viewers'], 44007)
    self.assertEqual(first['game'], '당구')


class HuyaTest(SourceCase):
  def test_fixture(self):
    items = huya.parse(load('huya_lives.json'))
    self.check_lives(items, 'huya', 'cn')
    first = items[0]
    self.assertEqual(first['id'], 'huya-live-998')
    self.assertEqual(first['url'], 'https://www.huya.com/998')
    self.assertEqual(first['viewers'], 5484333)
    self.assertEqual(first['game'], '主机游戏')


class DouyuTest(SourceCase):
  def test_fixture(self):
    items = douyu.parse(load('douyu_lives.json'))
    self.check_lives(items, 'douyu', 'cn')
    first = items[0]
    self.assertEqual(first['id'], 'douyu-live-9263298')
    self.assertEqual(first['url'], 'https://www.douyu.com/9263298')
    self.assertEqual(first['viewers'], 4965921)
    self.assertEqual(first['game'], '和平精英')


class AppStoreTest(unittest.TestCase):
  def test_chart_fixture(self):
    rows = appstore.parse_chart(load('appstore_chart_us.json'), 'us')
    self.assertEqual(len(rows), 6)
    self.assertEqual([r['rank'] for r in rows], [1, 2, 3, 4, 5, 6])
    for r in rows:
      self.assertTrue(r['id'].isdigit())
      self.assertTrue(r['icon'].startswith('https://') and 'mzstatic.com/' in r['icon'])
      self.assertTrue(r['icon'].endswith('/256x256bb.png'), r['icon'])
      self.assertTrue(r['url'].startswith('https://apps.apple.com/'))

  def test_chart_rejects_garbage(self):
    with self.assertRaises(ValueError):
      appstore.parse_chart({'nope': 1}, 'us')

  def test_resize_only_apple_cdn(self):
    self.assertIsNone(appstore.resize('https://evil.example/x/100x100bb.png', 512))
    self.assertIsNone(appstore.resize('javascript:alert(1)', 512))
    self.assertEqual(appstore.resize('https://is1-ssl.mzstatic.com/a/b.png/100x100bb.png', 512),
                     'https://is1-ssl.mzstatic.com/a/b.png/512x512bb.png')

  def test_lookup_and_merge(self):
    chart = appstore.parse_chart(load('appstore_chart_us.json'), 'us')
    details = appstore.parse_lookup(load('appstore_lookup_us.json'))
    self.assertEqual(len(details), 6)
    for d in details.values():
      self.assertNotIn('Games', d['store_genres'])
      self.assertTrue(d['icon_lg'].endswith('/512x512bb.png'))
    kr = [dict(chart[3], country='kr', rank=1)]  # same app charting in a second storefront
    games = appstore.merge({'us': chart, 'kr': kr}, details, lambda t, e: ([], False))
    ids = [g['id'] for g in games]
    self.assertEqual(ids[0], chart[3]['id'])  # two storefronts beat a single #1
    self.assertEqual(games[0]['ranks'], {'us': 4, 'kr': 1})
    self.assertEqual(games[0]['countries'], ['kr', 'us'])
    self.assertEqual(len(games), 6)  # Chess.com stays: Board is a casual store genre

  def test_merge_filters_non_casual_and_unknown(self):
    chart = [{'id': '1', 'name': 'Shooter', 'artist': '', 'icon': 'x', 'url': 'u', 'rank': 1, 'country': 'us'},
             {'id': '2', 'name': 'Solver', 'artist': '', 'icon': 'x', 'url': 'u', 'rank': 2, 'country': 'us'},
             {'id': '3', 'name': 'Mystery', 'artist': '', 'icon': 'x', 'url': 'u', 'rank': 3, 'country': 'us'},
             {'id': '4', 'name': 'Idle Hero', 'artist': '', 'icon': 'x', 'url': 'u', 'rank': 4, 'country': 'us'}]
    details = {'1': {'store_genres': ['Action', 'Strategy']}, '2': {'store_genres': ['Puzzle', 'Education']},
               '4': {'store_genres': ['Role-Playing']}}
    cls = lambda t, e: (['hybrid_casual'], True) if 'Idle' in t else ([], False)
    games = appstore.merge({'us': chart}, details, cls)
    self.assertEqual([g['id'] for g in games], ['4'])
    self.assertEqual(games[0]['genres'], ['hybrid_casual'])


if __name__ == '__main__':
  unittest.main()
