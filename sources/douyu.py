"""Douyu popular lives (CN)."""
from . import http
from .common import drop_empty, clean_text, dedupe, live_item, now_iso, parse_count

KIND = 'live'
PLATFORM = 'douyu'
LIST_URL = 'https://www.douyu.com/gapi/rkc/directory/mixList/0_0/1'
HEADERS = {'Referer': 'https://www.douyu.com/directory/all'}


def parse(payload, captured_at=None):
  if not isinstance(payload, dict):
    raise ValueError('Douyu: unexpected payload type')
  code = payload.get('code', 0)
  if code != 0:
    raise RuntimeError('Douyu API error code %s: %s' % (code, clean_text(payload.get('msg'))[:120]))
  captured_at = captured_at or now_iso()
  out = []
  for r in (payload.get('data') or {}).get('rl') or []:
    if not isinstance(r, dict) or r.get('type', 1) != 1:
      continue
    rid = r.get('rid')
    title = clean_text(r.get('rn'))
    if not rid or not title:
      continue
    out.append(live_item(
      PLATFORM, rid, region_group='cn', title=title, streamer=clean_text(r.get('nn')),
      game=clean_text(r.get('c2name')) or None, viewers=parse_count(r.get('ol')),
      thumbnail=r.get('rs16') or r.get('rs1'), url='https://www.douyu.com/%s' % rid, captured_at=captured_at))
  return dedupe(drop_empty(out, 'viewers'), 'viewers')


def fetch(config):
  cfg = config or {}
  return parse(http.get_json(LIST_URL, headers=HEADERS, timeout=cfg.get('request_timeout_seconds', 15)))
