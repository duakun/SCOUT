"""CHZZK (Naver) video search + popular lives (KR).

The module itself is the *video* source (KIND='video'). The attribute
``live`` (a SimpleNamespace with KIND='live', PLATFORM, fetch, parse) is the
live source; it is registered as ``sources.ALL['chzzk_live']``.
"""
import time
import types
import urllib.parse

from . import http
from .common import drop_empty, KST, clean_text, dedupe, iso_from_local, iso_from_unix, live_item, now_iso, parse_count, parse_duration, video_item

KIND = 'video'
PLATFORM = 'chzzk'
SOURCE = 'CHZZK search'
VIDEO_SEARCH_URL = 'https://api.chzzk.naver.com/service/v1/search/videos'
LIVES_URL = 'https://api.chzzk.naver.com/service/v1/lives?size=50&sortType=POPULAR'
HEADERS = {'Referer': 'https://chzzk.naver.com/', 'Origin': 'https://chzzk.naver.com'}
DEFAULT_KEYWORDS = ['모바일게임', '캐주얼게임', '퍼즐게임', '방치형', '하이퍼캐주얼']
THUMB_SIZE = '480'


def search_url(keyword, offset=0, size=50):
  return VIDEO_SEARCH_URL + '?' + urllib.parse.urlencode({'keyword': keyword, 'offset': offset, 'size': size})


def _check(payload):
  if not isinstance(payload, dict):
    raise ValueError('CHZZK: unexpected payload type')
  code = payload.get('code', 200)
  if code != 200:
    raise RuntimeError('CHZZK API error code %s: %s' % (code, clean_text(payload.get('message'))[:120]))
  return (payload.get('content') or {}).get('data') or []


def parse(payload):
  """Parse a /search/videos payload into video items."""
  out = []
  for row in _check(payload):
    if not isinstance(row, dict):
      continue
    v = row.get('video') if isinstance(row.get('video'), dict) else row
    channel = row.get('channel') or v.get('channel') or {}
    vno = v.get('videoNo')
    title = clean_text(v.get('videoTitle'))
    if not vno or not title:
      continue
    published = iso_from_local(v.get('publishDate'), KST) or iso_from_unix(v.get('publishDateAt'), millis=True)
    tags = [clean_text(t) for t in v.get('tags') or [] if isinstance(t, str) and t.strip()]
    out.append(video_item(
      PLATFORM, vno, region_group='kr', market='KR', source=SOURCE, title=title,
      creator=clean_text(channel.get('channelName')), url='https://chzzk.naver.com/video/%s' % vno,
      thumbnail=v.get('thumbnailImageUrl'), views=parse_count(v.get('readCount')),
      duration_seconds=parse_duration(v.get('duration')), published_at=published,
      category=clean_text(v.get('videoCategoryValue')) or None, tags=tags))
  return dedupe(drop_empty(out, 'views'), 'views')


def fetch(config):
  cfg = config or {}
  keywords = cfg.get('chzzk_keywords') or DEFAULT_KEYWORDS
  delay = float(cfg.get('request_delay_seconds', 0.3))
  timeout = cfg.get('request_timeout_seconds', 15)
  items = []
  for i, kw in enumerate(keywords):
    if i:
      time.sleep(delay)
    items.extend(parse(http.get_json(search_url(kw), headers=HEADERS, timeout=timeout)))
  return dedupe(items, 'views')


def parse_lives(payload, captured_at=None):
  """Parse a /lives payload into live items."""
  captured_at = captured_at or now_iso()
  out = []
  for r in _check(payload):
    if not isinstance(r, dict):
      continue
    channel = r.get('channel') or {}
    cid = channel.get('channelId')
    title = clean_text(r.get('liveTitle'))
    if not r.get('liveId') or not cid or not title:
      continue
    # liveImageUrl is null for geo-blocked (blindType='ABROAD') / adult lives -> fall back to channel avatar.
    thumb = (r.get('liveImageUrl') or r.get('defaultThumbnailImageUrl') or channel.get('channelImageUrl') or '')
    thumb = thumb.replace('{type}', THUMB_SIZE)
    out.append(live_item(
      PLATFORM, r['liveId'], region_group='kr', title=title, streamer=clean_text(channel.get('channelName')),
      game=clean_text(r.get('liveCategoryValue')) or None, viewers=parse_count(r.get('concurrentUserCount')),
      thumbnail=thumb, url='https://chzzk.naver.com/live/%s' % cid, captured_at=captured_at))
  return dedupe(drop_empty(out, 'viewers'), 'viewers')


def fetch_lives(config):
  cfg = config or {}
  return parse_lives(http.get_json(LIVES_URL, headers=HEADERS, timeout=cfg.get('request_timeout_seconds', 15)))


# Registry object for the live source (same platform, different KIND).
live = types.SimpleNamespace(KIND='live', PLATFORM=PLATFORM, fetch=fetch_lives, parse=parse_lives,
                             __name__=__name__ + '.live')
