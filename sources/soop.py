"""SOOP (ex-AfreecaTV) popular lives (KR)."""
from . import http
from .common import drop_empty, clean_text, dedupe, live_item, now_iso, parse_count

KIND = 'live'
PLATFORM = 'soop'
LIST_URL = ('https://live.sooplive.co.kr/api/main_broad_list_api.php'
            '?selectType=action&orderType=view_cnt&pageNo=1&lang=ko_KR')
HEADERS = {'Referer': 'https://www.sooplive.co.kr/'}


def _viewers(r):
  total = parse_count(r.get('total_view_cnt'))
  if total:
    return total
  pc, mobile = parse_count(r.get('pc_view_cnt')) or 0, parse_count(r.get('mobile_view_cnt')) or 0
  return (pc + mobile) or parse_count(r.get('current_view_cnt')) or 0


def parse(payload, captured_at=None):
  if not isinstance(payload, dict) or not isinstance(payload.get('broad'), list):
    raise ValueError('SOOP: unexpected payload (no broad[] list)')
  captured_at = captured_at or now_iso()
  out = []
  for r in payload['broad']:
    if not isinstance(r, dict):
      continue
    bno, uid = r.get('broad_no'), r.get('user_id')
    title = clean_text(r.get('broad_title'))
    if not bno or not uid or not title:
      continue
    game = clean_text(r.get('category_name')) or None
    if not game:
      cats = [c for c in r.get('category_tags') or [] if isinstance(c, str) and c.strip()]
      game = clean_text(cats[0]) if cats else None
    out.append(live_item(
      PLATFORM, bno, region_group='kr', title=title, streamer=clean_text(r.get('user_nick')), game=game,
      viewers=_viewers(r), thumbnail=r.get('broad_thumb'),
      url='https://play.sooplive.co.kr/%s/%s' % (uid, bno), captured_at=captured_at))
  return dedupe(drop_empty(out, 'viewers'), 'viewers')


def fetch(config):
  cfg = config or {}
  return parse(http.get_json(LIST_URL, headers=HEADERS, timeout=cfg.get('request_timeout_seconds', 15)))
