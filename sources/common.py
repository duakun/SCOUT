"""Pure helpers shared by source adapters (no network)."""
import html
import re
from datetime import datetime, timedelta, timezone

TAG_RE = re.compile(r'<[^>]+>')
NUM_RE = re.compile(r'^([0-9]+(?:\.[0-9]+)?)\s*([万萬亿億kKmMwW]?)\+?$')
UNITS = {'': 1, '万': 10_000, '萬': 10_000, 'w': 10_000, 'W': 10_000,
         '亿': 100_000_000, '億': 100_000_000, 'k': 1_000, 'K': 1_000, 'm': 1_000_000, 'M': 1_000_000}
KST = timezone(timedelta(hours=9))


def now_iso():
  return datetime.now(timezone.utc).isoformat(timespec='seconds')


def clean_text(raw):
  """Strip HTML tags, unescape entities, collapse whitespace."""
  if raw is None:
    return ''
  text = html.unescape(TAG_RE.sub('', str(raw)))
  return re.sub(r'\s+', ' ', text).strip()


def parse_count(raw):
  """'12,345' -> 12345, '1.2万' -> 12000, '3亿' -> 300000000. None if unparseable."""
  if raw is None or isinstance(raw, bool):
    return None
  if isinstance(raw, int):
    return raw
  if isinstance(raw, float):
    return int(raw)
  s = str(raw).strip().replace(',', '').replace(' ', '')
  if not s:
    return None
  m = NUM_RE.match(s)
  if not m:
    return None
  return int(round(float(m.group(1)) * UNITS[m.group(2)]))


def parse_duration(raw):
  """'m:ss' / 'h:mm:ss' / seconds (int or numeric str) -> int seconds, else None."""
  if raw is None or isinstance(raw, bool):
    return None
  if isinstance(raw, (int, float)):
    return int(raw) if raw >= 0 else None
  s = str(raw).strip()
  if not s:
    return None
  if s.isdigit():
    return int(s)
  parts = s.split(':')
  if len(parts) > 3 or not all(p.strip().isdigit() for p in parts):
    return None
  total = 0
  for p in parts:
    total = total * 60 + int(p)
  return total


def https_url(raw):
  """Normalise thumbnails: '//x' -> 'https://x', 'http://' -> 'https://'."""
  if not raw:
    return ''
  s = str(raw).strip()
  if s.startswith('//'):
    return 'https:' + s
  if s.startswith('http://'):
    return 'https://' + s[7:]
  return s


def iso_from_unix(ts, millis=False):
  try:
    ts = float(ts)
  except (TypeError, ValueError):
    return None
  if ts <= 0:
    return None
  if millis:
    ts /= 1000.0
  return datetime.fromtimestamp(ts, timezone.utc).isoformat(timespec='seconds')


def iso_from_local(raw, tz):
  """'YYYY-MM-DD HH:MM:SS' in ``tz`` -> ISO UTC."""
  if not raw:
    return None
  try:
    d = datetime.strptime(str(raw).strip(), '%Y-%m-%d %H:%M:%S').replace(tzinfo=tz)
  except ValueError:
    return None
  return d.astimezone(timezone.utc).isoformat(timespec='seconds')


def age_days(iso):
  if not iso:
    return None
  try:
    d = datetime.fromisoformat(iso.replace('Z', '+00:00'))
  except ValueError:
    return None
  return (datetime.now(timezone.utc) - d).total_seconds() / 86400


def video_item(platform, native_id, *, region_group, market, source, title, creator, url,
               thumbnail, views, duration_seconds, published_at, category, tags,
               likes=None, comments=None, description=''):
  return {
    'id': '%s-%s' % (platform, native_id), 'platform': platform, 'region_group': region_group,
    'title': title, 'creator': creator or '', 'url': url, 'thumbnail': https_url(thumbnail),
    'views': views or 0, 'views_global': views or 0, 'likes_global': likes, 'comments_global': comments,
    'duration_seconds': duration_seconds,
    'is_short': duration_seconds is not None and duration_seconds <= 180,
    'published_at': published_at, 'category': category or None, 'tags': list(tags or []),
    'source_type': 'video', 'is_live': False, 'sources': [source], 'markets': [market],
    'market_ranks': {}, 'description': (description or '')[:300],
  }


def live_item(platform, native_id, *, region_group, title, streamer, game, viewers, thumbnail, url,
              captured_at=None):
  return {
    'id': '%s-live-%s' % (platform, native_id), 'platform': platform, 'region_group': region_group,
    'title': title, 'streamer': streamer or '', 'game': game or None, 'viewers': viewers or 0,
    'thumbnail': https_url(thumbnail), 'url': url, 'captured_at': captured_at or now_iso(),
  }


def drop_empty(items, key):
  """Remove rows whose ``key`` count is missing or zero (unwatched / dead rows)."""
  return [it for it in items if (it.get(key) or 0) > 0]


def dedupe(items, prefer_key=None):
  """De-duplicate by id. Keeps first occurrence, merging 'sources'; with ``prefer_key``
  keeps the larger numeric value of that key."""
  out = {}
  for it in items:
    old = out.get(it['id'])
    if old is None:
      out[it['id']] = it
      continue
    keep = old
    if prefer_key and (it.get(prefer_key) or 0) > (old.get(prefer_key) or 0):
      keep = it
    if 'sources' in keep:
      keep['sources'] = list(dict.fromkeys(old.get('sources', []) + it.get('sources', [])))
    out[it['id']] = keep
  return list(out.values())
