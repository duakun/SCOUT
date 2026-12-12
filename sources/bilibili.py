"""Bilibili video search (CN)."""
import time
import urllib.error
import urllib.parse

from . import http
from .common import drop_empty, clean_text, dedupe, iso_from_unix, age_days, parse_count, parse_duration, video_item

KIND = 'video'
PLATFORM = 'bilibili'
SOURCE = 'Bilibili search'
WARMUP_URL = 'https://www.bilibili.com/'
SPI_URL = 'https://api.bilibili.com/x/frontend/finger/spi'  # returns buvid3/buvid4 as JSON
SEARCH_URL = 'https://api.bilibili.com/x/web-interface/search/type'
HEADERS = {'Referer': 'https://search.bilibili.com/', 'Origin': 'https://search.bilibili.com'}
DEFAULT_KEYWORDS = ['休闲手游', '小游戏', '消除游戏', '合成游戏', '解压小游戏']
DEFAULT_MAX_AGE_DAYS = 30


def search_url(keyword, *, page=1, pubtime_days=None, now=None):
  params = {'search_type': 'video', 'keyword': keyword, 'order': 'click', 'page': page}
  if pubtime_days:
    end = int(now or time.time())
    params['pubtime_begin_s'] = end - int(pubtime_days * 86400)
    params['pubtime_end_s'] = end
  return SEARCH_URL + '?' + urllib.parse.urlencode(params)


def check_code(payload):
  if not isinstance(payload, dict):
    raise ValueError('Bilibili: unexpected payload type')
  code = payload.get('code', 0)
  if code != 0:
    raise RuntimeError('Bilibili API error code %s: %s' % (code, clean_text(payload.get('message'))[:120]))


def parse(payload, max_age_days=None):
  """Parse a search/type payload. ``max_age_days`` (optional) drops older pubdates."""
  check_code(payload)
  data = payload.get('data') or {}
  out = []
  for r in data.get('result') or []:
    if not isinstance(r, dict) or r.get('type', 'video') != 'video':
      continue
    bvid = r.get('bvid') or (('av%s' % r['aid']) if r.get('aid') else None)
    title = clean_text(r.get('title'))
    if not bvid or not title:
      continue
    published = iso_from_unix(r.get('pubdate'))
    if max_age_days and published and (age_days(published) or 0) > max_age_days:
      continue
    tags = [t.strip() for t in str(r.get('tag') or '').split(',') if t.strip()]
    out.append(video_item(
      PLATFORM, bvid, region_group='cn', market='CN', source=SOURCE, title=title,
      creator=clean_text(r.get('author')), url='https://www.bilibili.com/video/' + bvid,
      thumbnail=r.get('pic'), views=parse_count(r.get('play')),
      duration_seconds=parse_duration(r.get('duration')), published_at=published,
      category=clean_text(r.get('typename')) or None, tags=tags,
      likes=parse_count(r.get('like')), comments=parse_count(r.get('review')),
      description=clean_text(r.get('description'))))
  return dedupe(drop_empty(out, 'views'), 'views')


def ensure_cookies(timeout=15):
  """Warm up www.bilibili.com; if it set no buvid3 (it often doesn't for non-browser
  clients), fetch device ids from the spi endpoint and put them into the shared jar."""
  http.warm_up(WARMUP_URL, timeout=timeout)
  if http.has_cookie('buvid3', 'bilibili.com'):
    return
  data = (http.get_json(SPI_URL, headers=HEADERS, timeout=timeout).get('data') or {})
  if data.get('b_3'):
    http.set_cookie('buvid3', data['b_3'], '.bilibili.com')
  if data.get('b_4'):
    http.set_cookie('buvid4', data['b_4'], '.bilibili.com')


def _search(keyword, max_age, use_pubtime, timeout, retry_delay):
  """One keyword search. On HTTP 412 (anti-bot) wait and retry once without the
  pubtime params; the age filter in parse() still applies."""
  try:
    return http.get_json(search_url(keyword, pubtime_days=max_age if use_pubtime else None),
                         headers=HEADERS, timeout=timeout)
  except urllib.error.HTTPError as e:
    if e.code != 412:
      raise
  time.sleep(retry_delay)
  try:
    return http.get_json(search_url(keyword), headers=HEADERS, timeout=timeout)
  except urllib.error.HTTPError as e:
    raise RuntimeError('Bilibili HTTP %s (anti-bot block) for keyword %r' % (e.code, keyword)) from None


def fetch(config):
  cfg = config or {}
  keywords = cfg.get('bilibili_keywords') or DEFAULT_KEYWORDS
  delay = float(cfg.get('request_delay_seconds', 0.3))
  max_age = cfg.get('bilibili_max_age_days', DEFAULT_MAX_AGE_DAYS)
  use_pubtime = cfg.get('bilibili_pubtime_filter', True)
  timeout = cfg.get('request_timeout_seconds', 15)
  ensure_cookies(timeout)
  items = []
  for i, kw in enumerate(keywords):
    if i:
      time.sleep(delay)
    payload = _search(kw, max_age, use_pubtime, timeout, retry_delay=max(2.0, delay * 4))
    items.extend(parse(payload, max_age_days=max_age))
  return dedupe(items, 'views')
