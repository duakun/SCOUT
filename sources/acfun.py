"""AcFun game-channel ranking (CN)."""
import time
import urllib.parse

from . import http
from .common import drop_empty, clean_text, dedupe, iso_from_unix, parse_count, video_item

KIND = 'video'
PLATFORM = 'acfun'
SOURCE = 'AcFun ranking'
RANK_URL = 'https://www.acfun.cn/rest/pc-direct/rank/channel'
HEADERS = {'Referer': 'https://www.acfun.cn/rank/list/'}
DEFAULT_PERIODS = ['DAY', 'WEEK']
GAME_CHANNEL_ID = 59


def rank_url(period='DAY', channel_id=GAME_CHANNEL_ID, limit=30):
  return RANK_URL + '?' + urllib.parse.urlencode({
    'channelId': channel_id, 'subChannelId': '', 'rankLimit': limit, 'rankPeriod': period})


def _duration(r):
  ms = r.get('durationMillis') or r.get('duration')
  if not ms:
    vl = r.get('videoList') or []
    ms = vl[0].get('durationMillis') if vl and isinstance(vl[0], dict) else None
  ms = parse_count(ms)
  return int(round(ms / 1000)) if ms else None


def parse(payload):
  if not isinstance(payload, dict):
    raise ValueError('AcFun: unexpected payload type')
  if payload.get('result', 0) != 0:
    raise RuntimeError('AcFun API error result %s' % payload.get('result'))
  out = []
  for r in payload.get('rankList') or []:
    if not isinstance(r, dict):
      continue
    did = r.get('dougaId') or r.get('contentId')
    title = clean_text(r.get('contentTitle') or r.get('title'))
    if not did or not title:
      continue
    user = r.get('user') if isinstance(r.get('user'), dict) else {}
    channel = r.get('channel') if isinstance(r.get('channel'), dict) else {}
    tags = [clean_text(t.get('name')) for t in r.get('tagList') or [] if isinstance(t, dict) and t.get('name')]
    out.append(video_item(
      PLATFORM, 'ac%s' % did, region_group='cn', market='CN', source=SOURCE, title=title,
      creator=clean_text(r.get('userName') or user.get('name')), url='https://www.acfun.cn/v/ac%s' % did,
      thumbnail=r.get('coverUrl') or r.get('videoCover'), views=parse_count(r.get('viewCount')),
      duration_seconds=_duration(r),
      published_at=iso_from_unix(r.get('contributeTime') or r.get('createTimeMillis'), millis=True),
      category=clean_text(channel.get('name') or r.get('channelName')) or None, tags=tags,
      likes=parse_count(r.get('likeCount')), comments=parse_count(r.get('commentCount')),
      description=clean_text(r.get('contentDesc') or r.get('description'))))
  return dedupe(drop_empty(out, 'views'), 'views')


def fetch(config):
  cfg = config or {}
  periods = cfg.get('acfun_rank_periods') or DEFAULT_PERIODS
  delay = float(cfg.get('request_delay_seconds', 0.3))
  timeout = cfg.get('request_timeout_seconds', 15)
  items = []
  for i, period in enumerate(periods):
    if i:
      time.sleep(delay)
    items.extend(parse(http.get_json(rank_url(period), headers=HEADERS, timeout=timeout)))
  return dedupe(items, 'views')
