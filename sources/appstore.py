"""App Store top free games (US/KR/JP/VN/CN), filtered to casual-style sub-genres.

Gives the dashboard real, current game artwork: icons are hotlinked from Apple's CDN
(mzstatic.com), never copied into the repo.

Not part of sources.ALL (that registry is for videos/lives); the collector calls
fetch() separately and stores the result as state['hot_games'].
"""
import re

from . import http
from .common import clean_text, now_iso

KIND = 'chart'
PLATFORM = 'appstore'
COUNTRIES = ('us', 'kr', 'jp', 'vn', 'cn')
CHART_URL = 'https://itunes.apple.com/%s/rss/topfreeapplications/limit=%d/genre=6014/json'
LOOKUP_URL = 'https://itunes.apple.com/lookup?id=%s&country=%s&entity=software&lang=en_us'
# Store sub-genres that cover casual, hyper-casual and most hybrid-casual titles.
CASUAL_STORE_GENRES = {'Casual', 'Puzzle', 'Board', 'Card', 'Word', 'Family', 'Trivia', 'Arcade'}
# Solver/timer utilities that Apple lists under Puzzle + Education are not games to watch.
EXCLUDE_STORE_GENRES = {'Education', 'Educational', 'Utilities', 'Casino'}
SIZE_RE = re.compile(r'/\d+x\d+bb\.(png|jpg|jpeg|webp)$')


def resize(url, px):
  """mzstatic artwork URLs end in /WxHbb.ext; any size can be requested."""
  if not url or not isinstance(url, str):
    return None
  if not url.startswith('https://') or 'mzstatic.com/' not in url:
    return None
  return SIZE_RE.sub('/%dx%dbb.png' % (px, px), url) if SIZE_RE.search(url) else url


def parse_chart(payload, country):
  """RSS JSON -> [{id, name, artist, icon, url, rank, country}]"""
  if not isinstance(payload, dict) or not isinstance(payload.get('feed'), dict):
    raise ValueError('App Store %s: unexpected payload (no feed)' % country)
  entries = payload['feed'].get('entry') or []
  if isinstance(entries, dict):
    entries = [entries]
  out = []
  for rank, e in enumerate(entries, 1):
    try:
      app_id = str(e['id']['attributes']['im:id'])
      name = clean_text(e['im:name']['label'])
    except (KeyError, TypeError):
      continue
    if not app_id.isdigit() or not name:
      continue
    images = e.get('im:image') or []
    icon = images[-1].get('label') if images and isinstance(images[-1], dict) else None
    link = e.get('link')
    if isinstance(link, list):
      link = link[0] if link else {}
    url = (link or {}).get('attributes', {}).get('href') if isinstance(link, dict) else None
    out.append({'id': app_id, 'name': name, 'artist': clean_text((e.get('im:artist') or {}).get('label')),
                'icon': resize(icon, 256), 'url': url or 'https://apps.apple.com/%s/app/id%s' % (country, app_id),
                'rank': rank, 'country': country})
  return out


def parse_lookup(payload):
  """lookup JSON -> {id: {store_genres, icon_lg, screenshot, rating, rating_count, name_en}}"""
  out = {}
  for r in (payload or {}).get('results') or []:
    if not isinstance(r, dict) or not r.get('trackId'):
      continue
    shots = [u for u in (r.get('screenshotUrls') or []) if isinstance(u, str)]
    out[str(r['trackId'])] = {
      'store_genres': [g for g in (r.get('genres') or []) if isinstance(g, str) and g != 'Games'],
      'icon_lg': resize(r.get('artworkUrl512'), 512),
      'screenshot': resize(shots[0], 392) if shots and resize(shots[0], 392) else None,
      'rating': round(float(r['averageUserRating']), 2) if isinstance(r.get('averageUserRating'), (int, float)) else None,
      'rating_count': r.get('userRatingCount') if isinstance(r.get('userRatingCount'), int) else None,
      'name_en': clean_text(r.get('trackName')),
    }
  return out


def merge(charts, details, classify=None, limit=30):
  """Combine per-country charts, keep casual-style games, rank by heat across storefronts.

  charts: {country: [chart rows]}; details: {id: lookup info}; classify(title, extra) -> (genres, is_mobile)."""
  games = {}
  for country, rows in charts.items():
    for row in rows:
      g = games.get(row['id'])
      if g is None:
        g = games[row['id']] = {k: row[k] for k in ('id', 'name', 'artist', 'icon', 'url')}
        g['ranks'] = {}
      g['ranks'][country] = min(row['rank'], g['ranks'].get(country, 10**6))
      if country == 'us' and row.get('url'):
        g['url'] = row['url']
  out = []
  for g in games.values():
    info = details.get(g['id']) or {}
    store = info.get('store_genres') or []
    name = info.get('name_en') or g['name']
    genres, _ = classify(name, ' '.join(store)) if classify else ([], True)
    if set(store) & EXCLUDE_STORE_GENRES:
      continue
    if info and not (set(store) & CASUAL_STORE_GENRES) and not genres:
      continue
    if not info and not genres:
      continue  # unknown sub-genre and no casual keyword: skip rather than guess
    g.update({k: info.get(k) for k in ('icon_lg', 'screenshot', 'rating', 'rating_count')})
    g['icon_lg'] = g['icon_lg'] or resize(g['icon'], 512)
    g['store_genres'] = store
    g['genres'] = genres
    g['best_rank'] = min(g['ranks'].values())
    g['countries'] = sorted(g['ranks'], key=lambda c: g['ranks'][c])
    # Charting high in several storefronts beats a single #1: sum of (101 - rank) per storefront.
    g['heat'] = sum(max(0, 101 - r) for r in g['ranks'].values())
    out.append(g)
  out.sort(key=lambda g: (-g['heat'], g['best_rank'], g['id']))
  return out[:limit]


def fetch(config, classify=None):
  cfg = config or {}
  timeout = cfg.get('request_timeout_seconds', 15)
  per_country = int(cfg.get('hot_games_chart_size', 100))
  charts, errors = {}, []
  for c in cfg.get('hot_games_countries') or COUNTRIES:
    try:
      charts[c] = parse_chart(http.get_json(CHART_URL % (c, per_country), timeout=timeout), c)
    except Exception as exc:  # one storefront failing must not drop the others
      errors.append('%s: %s' % (c, type(exc).__name__))
  if not charts:
    raise ValueError('all App Store charts failed (%s)' % ', '.join(errors))
  # Look each app up in the first storefront that charted it (CN-only titles are absent from the US store).
  home = {}
  for c, rows in charts.items():
    for row in rows:
      home.setdefault(row['id'], c)
  details = {}
  by_country = {}
  for app_id, c in home.items():
    by_country.setdefault(c, []).append(app_id)
  for c, ids in by_country.items():
    for i in range(0, len(ids), 100):
      try:
        details.update(parse_lookup(http.get_json(LOOKUP_URL % (','.join(ids[i:i + 100]), c), timeout=timeout)))
      except Exception as exc:
        errors.append('lookup %s: %s' % (c, type(exc).__name__))
  games = merge(charts, details, classify, int(cfg.get('max_hot_games', 30)))
  return {'games': games, 'countries': sorted(charts), 'errors': errors, 'captured_at': now_iso()}
