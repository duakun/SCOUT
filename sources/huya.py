"""Huya popular lives (CN)."""
import time
import urllib.parse

from . import http
from .common import drop_empty, clean_text, dedupe, live_item, now_iso, parse_count

KIND = 'live'
PLATFORM = 'huya'
LIST_URL = 'https://www.huya.com/cache.php'
HEADERS = {'Referer': 'https://www.huya.com/l'}
# gameId 0 = all categories. Optional extra ids via config['huya_game_ids'],
# e.g. 2336 (王者荣耀) / 3203 (和平精英) as seen in the payload's ``gid`` field.
DEFAULT_GAME_IDS = [0]


def list_url(game_id=0, page=1):
  return LIST_URL + '?' + urllib.parse.urlencode({
    'm': 'LiveList', 'do': 'getLiveListByPage', 'gameId': game_id, 'tagAll': 0, 'page': page})


def parse(payload, captured_at=None):
  if not isinstance(payload, dict):
    raise ValueError('Huya: unexpected payload type')
  status = payload.get('status', 200)
  if status != 200:
    raise RuntimeError('Huya API error status %s: %s' % (status, clean_text(payload.get('message'))[:120]))
  captured_at = captured_at or now_iso()
  out = []
  for r in (payload.get('data') or {}).get('datas') or []:
    if not isinstance(r, dict):
      continue
    room = r.get('profileRoom') or r.get('privateHost')
    title = clean_text(r.get('introduction') or r.get('roomName'))
    if not room or not title:
      continue
    out.append(live_item(
      PLATFORM, room, region_group='cn', title=title, streamer=clean_text(r.get('nick')),
      game=clean_text(r.get('gameFullName')) or None, viewers=parse_count(r.get('totalCount')),
      thumbnail=r.get('screenshot'), url='https://www.huya.com/%s' % room, captured_at=captured_at))
  return dedupe(drop_empty(out, 'viewers'), 'viewers')


def fetch(config):
  cfg = config or {}
  delay = float(cfg.get('request_delay_seconds', 0.3))
  timeout = cfg.get('request_timeout_seconds', 15)
  items = []
  for i, gid in enumerate(cfg.get('huya_game_ids') or DEFAULT_GAME_IDS):
    if i:
      time.sleep(delay)
    items.extend(parse(http.get_json(list_url(gid), headers=HEADERS, timeout=timeout)))
  return dedupe(items, 'viewers')
