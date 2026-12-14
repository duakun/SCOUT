#!/usr/bin/env python3
"""SCOUT offline video analyzer: classifies ranked game videos by OBSERVED gameplay (Lane B)
and writes Social Video Analysis v3.0 creative reports (Lane A) with the Gemini API.

Outputs (contract: analysis/CONTRACT.md): data/analysis/index.json, reports.json, last_run.json,
plus jobs.json (internal queue/cache bookkeeping, not read by the page).
Stdlib only. The API key is read from env GEMINI_API_KEY or ~/.scout_global/gemini_api_key and
is never printed, logged or written.
"""
import argparse
import base64
import json
import os
import sys
import tempfile
import time
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

from analysis import CLASSIFIER_VERSION, PROMPT_VERSION
from analysis import cross as xr
from analysis import dedup, gemini, media, rules
from analysis import schema as sc
from analysis import validate as val

ROOT = Path(__file__).resolve().parent
STATE_FILE = ROOT / 'data' / 'state.json'
CONFIG_FILE = ROOT / 'config.json'
OUT_DIR = ROOT / 'data' / 'analysis'
PROMPT_FILE = ROOT / 'analysis' / 'prompt_scout_v1.md'

DEFAULT_ANALYSIS = {'model': 'gemini-3.8-flash', 'rpm': 5, 'max_calls': 15, 'top_n': 30,
                    'long_video_threshold_s': 600, 'windows': {'head_s': 180, 'mid_span_s': 120}, 'max_trim_s': 300}
VPLATS = ['youtube', 'bilibili', 'acfun', 'chzzk']
PALIAS = {'afreecatv': 'soop', 'afreeca': 'soop', 'sooplive': 'soop', 'chzzklive': 'chzzk'}
WIN_MS = {'24h': 864e5, '7d': 6048e5, '30d': 2592e6}
STALE_MS = 1728e5
PRIORITY = ('7d', '24h', '30d')
STATUSES = ('completed', 'blocked', 'failed', 'pending')
JOB_TTL_DAYS = 60  # jobs.json keeps entries absent from state.json this long (returning videos stay cache hits)
NO_KEY_MSG = ('Chưa có GEMINI_API_KEY (biến môi trường hoặc ~/.scout_global/gemini_api_key): '
              'bỏ qua bước phân tích video bằng AI.')


# ------------------------------------------------------------------ io helpers
def read_json(path, default):
  try:
    return json.loads(Path(path).read_text(encoding='utf-8'))
  except (FileNotFoundError, ValueError, OSError):
    return default


def atomic_json(path, obj):
  path = Path(path)
  path.parent.mkdir(parents=True, exist_ok=True)
  fd, tmp = tempfile.mkstemp(prefix='.scout-', suffix='.tmp', dir=str(path.parent))
  try:
    with os.fdopen(fd, 'w', encoding='utf-8') as f:
      f.write(json.dumps(obj, ensure_ascii=False, separators=(',', ':')) + '\n')
      f.flush()
      os.fsync(f.fileno())
    os.replace(tmp, path)
  finally:
    if os.path.exists(tmp):
      os.unlink(tmp)


def iso(dt):
  return dt.astimezone(timezone.utc).isoformat(timespec='seconds').replace('+00:00', 'Z')


def utcnow():
  return datetime.now(timezone.utc)


def load_config(path=CONFIG_FILE):
  conf = read_json(path, {}).get('analysis') or {}
  out = {**DEFAULT_ANALYSIS, **conf}
  out['windows'] = {**DEFAULT_ANALYSIS['windows'], **(conf.get('windows') or {})}
  return out


# ------------------------------------------------------------------ candidate selection (mirrors index.html)
def pkey(p, default):
  k = ''.join(ch for ch in str(p or default).lower() if ch.isascii() and ch.isalnum())
  return PALIAS.get(k, k)


def parse_ms(raw):
  if not raw:
    return None
  try:
    d = datetime.fromisoformat(str(raw).replace('Z', '+00:00'))
  except (TypeError, ValueError):
    return None
  if d.tzinfo is None:
    d = d.replace(tzinfo=timezone.utc)
  return d.timestamp() * 1000


def _num(x):
  try:
    n = float(x)
    return n if n == n and n not in (float('inf'), float('-inf')) else 0
  except (TypeError, ValueError):
    return 0


def normalize_videos(state):
  raw = state.get('videos') if isinstance(state.get('videos'), list) else []
  has_genre = any(isinstance(v.get('genres'), list) or isinstance(v.get('is_mobile'), bool) for v in raw)
  out = []
  for v in raw:
    if not isinstance(v, dict):
      continue
    platform = pkey(v.get('platform'), 'youtube')
    views = v.get('views') if v.get('views') is not None else v.get('views_global')
    out.append({**v, 'platform': platform, 'views': _num(views),
                'genres': v.get('genres') if isinstance(v.get('genres'), list) else [], '_t': parse_ms(v.get('published_at'))})
  return out, has_genre


def ref_ms(state, now):
  n = now.timestamp() * 1000
  u = parse_ms(state.get('updated_at'))
  return u if u is not None and n - u > STALE_MS else n


def rank_list(state, window, now, vids=None):
  """index.html rankList() with default filters: all available platforms, all regions/formats, g=mobile."""
  vids, has_genre = vids or normalize_videos(state)
  ref, win = ref_ms(state, now), WIN_MS[window]
  avail = {p for p in VPLATS if any(v['platform'] == p for v in vids)}
  rows = [v for v in vids if v['platform'] in avail and (not has_genre or len(v['genres']) > 0)
          and v['_t'] is not None and ref - v['_t'] <= win]
  rows.sort(key=lambda v: (-v['views'], -v['_t']))
  return rows


def select_candidates(state, now, top_n=30):
  """Top N of 7 days, then top N of 24 h, then top N of 30 days (deduped, in that priority)."""
  norm = normalize_videos(state)
  seen, out = set(), []
  for w in PRIORITY:
    for v in rank_list(state, w, now, norm)[:top_n]:
      if v.get('id') and v['id'] not in seen:
        seen.add(v['id'])
        out.append((v, w))
  return out


# ------------------------------------------------------------------ persistent store
class Store:
  """jobs.json = full queue/cache (every job ever, with its report); index.json + reports.json = projection
  limited to ids in the current state.json (plus cross ids and originals of emitted duplicates), so the
  published files do not grow forever. A video that comes back is still a cache hit via jobs.json."""

  def __init__(self, out_dir, visible_ids=None):
    self.visible = set(visible_ids) if visible_ids is not None else None
    self.dir = Path(out_dir)
    self.index_path = self.dir / 'index.json'
    self.reports_path = self.dir / 'reports.json'
    self.jobs_path = self.dir / 'jobs.json'
    self.last_run_path = self.dir / 'last_run.json'
    self.index = read_json(self.index_path, {}) or {}
    self.reports = read_json(self.reports_path, {}) or {}
    if not isinstance(self.reports.get('items'), dict):
      self.reports = {'schema': 1, 'updated_at': None, 'items': {}, 'cross': None}
    jobs = read_json(self.jobs_path, {}) or {}
    self.jobs = jobs.get('items') if isinstance(jobs.get('items'), dict) else {}
    for vid, job in self.jobs.items():
      if isinstance(job, dict) and isinstance(job.get('report'), dict):
        self.reports['items'].setdefault(vid, job['report'])
    self._recover()

  def _recover(self):
    """Rebuild missing job entries from index.json / reports.json (jobs.json lost, or crash between writes)."""
    idx_items = self.index.get('items') if isinstance(self.index.get('items'), dict) else {}
    cv = self.index.get('classifier_version') or CLASSIFIER_VERSION
    for vid, it in idx_items.items():
      if vid in self.jobs or not isinstance(it, dict) or it.get('status') not in STATUSES:
        continue
      rep = self.reports['items'].get(it.get('duplicate_of') or vid) or {}
      key = dedup.cache_key(vid, rep.get('model') or self.index.get('model'), rep.get('prompt_version') or self.index.get('prompt_version'), cv)
      self.jobs[vid] = {'status': it['status'], 'cache_key': key, 'attempts': it.get('attempts') or 0,
                        'reason': it.get('reason'), 'analyzed_at': it.get('analyzed_at'), 'last_attempt_at': it.get('analyzed_at'),
                        'limited_footage': bool(it.get('limited_footage')), 'duplicate_of': it.get('duplicate_of'),
                        'labels': {k: it.get(k) for k in ('game_type', 'confidence', 'footage_type')} if it['status'] == 'completed' else None}
    for vid, rep in self.reports['items'].items():
      job = self.jobs.get(vid)
      if job and job.get('status') == 'completed':
        continue
      c = rep.get('classification') or {}
      if c.get('game_type') not in sc.GAME_TYPES:
        continue
      self.jobs[vid] = {**(job or {}), 'status': 'completed', 'reason': None, 'duplicate_of': None,
                        'cache_key': dedup.cache_key(vid, rep.get('model'), rep.get('prompt_version'), cv),
                        'attempts': max(1, int((job or {}).get('attempts') or 0)), 'analyzed_at': rep.get('analyzed_at'),
                        'labels': {'game_type': c.get('game_type'), 'confidence': c.get('confidence'), 'footage_type': rep.get('footage_type')},
                        'limited_footage': bool((job or {}).get('limited_footage'))}

  # -- projection
  def index_item(self, vid, job):
    status = job.get('status')
    labels = job.get('labels') or {}
    dup = job.get('duplicate_of')
    limited = bool(job.get('limited_footage'))
    if status == 'completed' and dup:
      orig = self.jobs.get(dup) or {}
      if orig.get('status') != 'completed' or not orig.get('labels'):
        status, labels = 'pending', {}
      else:
        labels, limited = orig['labels'], bool(orig.get('limited_footage'))
    done = status == 'completed'
    return {'status': status,
            'game_type': labels.get('game_type') if done else None,
            'confidence': labels.get('confidence') if done else None,
            'footage_type': labels.get('footage_type') if done else None,
            'limited_footage': limited,
            'duplicate_of': dup if done else None,
            'reason': job.get('reason') if status in ('blocked', 'failed') else None,
            'analyzed_at': job.get('analyzed_at') if done else None,
            'attempts': int(job.get('attempts') or 0)}

  def emitted_ids(self):
    cross = self.reports.get('cross') or {}
    if self.visible is None:
      ids = set(self.jobs)
    else:
      ids = {v for v in self.jobs if v in self.visible} | {v for v in cross.get('video_ids') or [] if v in self.jobs}
    ids |= {self.jobs[v].get('duplicate_of') for v in list(ids) if self.jobs[v].get('duplicate_of') in self.jobs}
    return ids

  def prune(self, now, ttl_days=JOB_TTL_DAYS):
    """Drop jobs (and their reports) not in state.json whose last activity is older than ``ttl_days``."""
    if self.visible is None:
      return []
    stamp = iso(now)
    for vid in self.visible & set(self.jobs):
      self.jobs[vid]['last_seen_at'] = stamp
    cutoff = now - timedelta(days=ttl_days)
    cross_ids = set((self.reports.get('cross') or {}).get('video_ids') or [])

    def last_activity(job):
      ts = [parse_ms(job.get(k)) for k in ('last_seen_at', 'analyzed_at', 'last_attempt_at')]
      ts = [t for t in ts if t is not None]
      return datetime.fromtimestamp(max(ts) / 1000, timezone.utc) if ts else None
    stale = {vid for vid, job in self.jobs.items()
             if vid not in self.visible and vid not in cross_ids and (last_activity(job) or cutoff) <= cutoff}
    stale -= {j.get('duplicate_of') for v, j in self.jobs.items() if v not in stale}  # keep originals of kept duplicates
    for vid in stale:
      del self.jobs[vid]
      self.reports['items'].pop(vid, None)
    return sorted(stale)

  def save(self, model, now):
    stamp = iso(now)
    self.prune(now)
    for vid, rep in self.reports['items'].items():
      if vid in self.jobs:
        self.jobs[vid]['report'] = rep
    ids = self.emitted_ids()
    items = {vid: self.index_item(vid, self.jobs[vid]) for vid in sorted(ids)}
    counts = {s: 0 for s in STATUSES}
    for it in items.values():
      counts[it['status']] += 1
    cross = self.reports.get('cross')
    reports_out = {'schema': 1, 'updated_at': stamp,
                   'items': {vid: self.reports['items'][vid] for vid in sorted(ids) if vid in self.reports['items']},
                   'cross': cross}
    index = {'schema': 1, 'updated_at': stamp, 'prompt_version': PROMPT_VERSION, 'classifier_version': CLASSIFIER_VERSION,
             'model': model, 'counts': counts, 'items': items,
             'cross': {'available': bool(cross), 'video_ids': list((cross or {}).get('video_ids') or []),
                       'generated_at': (cross or {}).get('generated_at')}}
    # Order matters for crash safety: reports, then jobs, then the index the page reads.
    atomic_json(self.reports_path, reports_out)
    atomic_json(self.jobs_path, {'schema': 1, 'updated_at': stamp, 'items': self.jobs})
    atomic_json(self.index_path, index)
    self.index = index

  def originals(self):
    return {vid: j.get('fp') for vid, j in self.jobs.items()
            if j.get('status') == 'completed' and not j.get('duplicate_of') and vid in self.reports['items'] and j.get('fp')}


# ------------------------------------------------------------------ network helpers (real runs only)
def fetch_bytes(url, timeout=10, max_bytes=2_000_000):
  """Public thumbnail fetch (no key). None on any failure."""
  if not str(url or '').startswith(('https://', 'http://')):
    return None
  try:
    req = urllib.request.Request(url, headers={'User-Agent': 'Mozilla/5.0 SCOUT-Analyzer'})
    with urllib.request.urlopen(req, timeout=timeout) as r:
      return r.read(max_bytes)
  except Exception:  # noqa: BLE001 - optional signal, skip silently
    return None


class BudgetExhausted(Exception):
  pass


# ------------------------------------------------------------------ analyzer
class Analyzer:
  def __init__(self, cfg, store, client, *, model, max_calls, force=False, now=utcnow, sleep=time.sleep,
               clock=time.monotonic, log=None, local_media=media.local_media, fetch=fetch_bytes, ffmpeg=None, prompt=None):
    self.cfg, self.store, self.client, self.model = cfg, store, client, gemini.model_path(model)[len('models/'):]
    self.max_calls, self.force = int(max_calls), force
    self.now, self.sleep, self.clock = now, sleep, clock
    self._log = log or (lambda m: print(m, file=sys.stderr, flush=True))
    self.local_media, self.fetch, self.ffmpeg = local_media, fetch, ffmpeg
    self.prompt = prompt if prompt is not None else PROMPT_FILE.read_text(encoding='utf-8')
    self.interval = 60.0 / max(1, int(cfg.get('rpm') or 10))
    self.calls = 0
    self._last_call = None
    self.stop_reason = None
    self.exit_code = 0
    self.stats = {'completed': 0, 'blocked': 0, 'failed': 0, 'pending': 0, 'cache_hits': 0, 'duplicates': 0,
                  'reclassified': 0, 'skipped_blocked': 0, 'skipped_failed': 0, 'validation_retries': 0}
    self.cross_built = False

  def log(self, msg):
    self._log(self.client.redact(msg) if hasattr(self.client, 'redact') else gemini.redact(msg))

  def key(self, vid):
    return dedup.cache_key(vid, self.model, PROMPT_VERSION, CLASSIFIER_VERSION)

  def save(self):
    self.store.save(self.model, self.now())

  # -- model calls with budget + RPM pacing
  def generate(self, parts, schema, system, media_resolution='MEDIA_RESOLUTION_LOW'):
    if self.calls >= self.max_calls:
      raise BudgetExhausted()
    if self._last_call is not None:
      wait = self._last_call + self.interval - self.clock()
      if wait > 0:
        self.sleep(wait)
    self.calls += 1
    self._last_call = self.clock()
    try:
      return self.client.generate(self.model, parts, schema, system=system, media_resolution=media_resolution)
    finally:
      self._last_call = self.clock()

  # -- one video
  def _intro(self, video, windows, limited):
    lines = ['VIDEO CẦN PHÂN TÍCH',
             '- video_id: %s' % video.get('id'),
             '- nền tảng: %s' % video.get('platform'),
             '- tiêu đề (metadata, không phải bằng chứng gameplay): %s' % str(video.get('title') or '')[:300],
             '- thời lượng gốc: %s s' % (video.get('duration_seconds') if video.get('duration_seconds') else 'Unknown'),
             '- số liệu hiệu quả: Not provided',
             'Các đoạn được xem (giây của video GỐC): ' + ', '.join('%d–%d s' % (s, e) for s, e in windows)]
    if limited:
      lines.append('Chỉ xem một phần video (hoặc video rất ngắn): đánh dấu điều không thấy là unknown.')
    if len(windows) > 1:
      lines.append('Mỗi đoạn được gửi riêng, theo thứ tự. Đổi mốc thời gian trong từng đoạn sang giây GỐC bằng cách cộng giây bắt đầu của đoạn đó.')
    return gemini.text_part('\n'.join(lines))

  def _observe(self, video, windows, limited, media_parts):
    parts = [self._intro(video, windows, limited)] + media_parts
    errors = None
    for attempt in (1, 2):
      p = parts if attempt == 1 else parts + [gemini.text_part(val.strict_note(errors, windows))]
      try:
        record, _usage = self.generate(p, sc.OBSERVATION_SCHEMA, self.prompt)
        errors = val.validate(record, windows)
      except gemini.InvalidOutput as e:
        record, errors = None, [str(e)]
      if not errors:
        return record
      self.log('  bản ghi bị từ chối (lần %d): %s' % (attempt, '; '.join(errors[:3])))
      if attempt == 1:
        self.stats['validation_retries'] += 1
    raise gemini.RequestFailed('Bản ghi không hợp lệ sau 2 lần: %s' % errors[0][:160])

  def analyse(self, video):
    windows, limited = media.windows_for(video, self.cfg)
    if video.get('platform') == 'youtube':
      url = media.youtube_url(video)
      if not url:
        raise gemini.MediaBlocked('Không có URL YouTube hợp lệ')
      whole = len(windows) == 1 and video.get('duration_seconds') and windows[0] == [0, int(round(float(video['duration_seconds'])))]
      mparts = []
      for i, (s, e) in enumerate(windows):
        if len(windows) > 1:
          mparts.append(gemini.text_part('ĐOẠN %d: giây gốc %d–%d' % (i + 1, s, e)))
        mparts.append(gemini.video_part(url) if whole else gemini.video_part(url, s, e))
      record = self._observe(video, windows, limited, mparts)
      fingerprint = media.url_fingerprint(video)
    else:
      uploaded = []
      try:
        with self.local_media(video, windows) as files:
          fingerprint = media.file_fingerprint([f for f, _ in files])
          mparts = []
          for i, (path, (s, e)) in enumerate(files):
            f = self.client.upload_file(path, 'video/mp4', display_name='scout-%s-%d' % (video.get('id'), i))
            uploaded.append(f['name'])
            f = self.client.wait_active(f['name'])
            if len(files) > 1:
              mparts.append(gemini.text_part('ĐOẠN %d: giây gốc %d–%d (tệp bắt đầu ở giây 0 = giây gốc %d)' % (i + 1, s, e, s)))
            mparts.append(gemini.video_part(f.get('uri'), mime_type=f.get('mimeType') or 'video/mp4'))
          windows = [w for _, w in files]
          record = self._observe(video, windows, limited, mparts)
      finally:
        for name in uploaded:
          self.client.delete_file(name)
    return record, windows, limited, fingerprint

  def build_report(self, video, record, windows, classification, fingerprint, stamp):
    num = lambda x: x if isinstance(x, (int, float)) and not isinstance(x, bool) else None  # noqa: E731
    ev = [{**e, 'start_s': num(e.get('start_s')), 'end_s': num(e.get('end_s'))} for e in record.get('evidence') or []]
    # unknown / absent_in_this_video items may carry null times (not visible ≠ nonexistent); they go last
    ev.sort(key=lambda e: (e['start_s'] is None, e['start_s'] or 0, e['end_s'] or 0))
    tl = sorted(record.get('timeline') or [], key=lambda r: (r['start_s'], r['end_s']))
    la = record['lane_a']
    hook = la['hook']
    return {
      'video_id': video['id'], 'url': video.get('url'), 'platform': video.get('platform'), 'title': video.get('title'),
      'duration_seconds': video.get('duration_seconds'),
      'analyzed_windows': [{'start_s': s, 'end_s': e} for s, e in windows],
      'footage_type': record['footage_type'], 'gameplay_presence': record['gameplay_presence'],
      'game_hint': record.get('game_hint') or None,
      'classification': classification,
      'evidence': [{k: e[k] for k in ('start_s', 'end_s', 'dimension', 'status', 'observation')} for e in ev],
      'timeline': [{k: r[k] for k in ('start_s', 'end_s', 'seen_heard', 'technique', 'viewer_effect_hypothesis')} for r in tl],
      'lane_a': {'hook': {'present': hook['present'], 'timestamp_s': hook.get('timestamp_s') if hook['present'] else None,
                          'text': hook.get('text') or ('Absent' if not hook['present'] else '')},
                 'keeps_watching': la['keeps_watching'], 'improvements': la['improvements'], 'takeaway': la['takeaway'],
                 'metrics': sc.METRICS_TEXT},
      'model': self.model, 'prompt_version': PROMPT_VERSION, 'analyzed_at': stamp, 'source_fingerprint': fingerprint,
    }

  def _fp(self, video):
    dh = None
    if self.ffmpeg and video.get('thumbnail'):
      img = self.fetch(video['thumbnail'])
      dh = dedup.dhash_image(img, self.ffmpeg) if img else None
    return dedup.fingerprint(video, dh)

  def process(self, video):
    vid = video['id']
    jobs = self.store.jobs
    job = jobs.get(vid)
    key = self.key(vid)
    decision = dedup.decide(job, key, self.now(), self.force, has_record=bool((job or {}).get('record')))
    if decision == 'cached':
      self.stats['cache_hits'] += 1
      return 'cached'
    if decision in ('skip_blocked', 'skip_failed'):
      self.stats[decision.replace('skip_', 'skipped_')] += 1
      return decision
    if decision == 'reclassify':
      c = rules.classify(job['record'], job.get('limited_footage'))
      job.update(cache_key=key, labels={**(job.get('labels') or {}), 'game_type': c['game_type'], 'confidence': c['confidence']})
      if vid in self.store.reports['items']:
        self.store.reports['items'][vid]['classification'] = c
      self.stats['reclassified'] += 1
      self.save()
      return 'reclassified'
    fp = self._fp(video)
    orig, rule = dedup.find_duplicate(vid, fp, self.store.originals())
    if orig and not self.force:
      jobs[vid] = {'status': 'completed', 'cache_key': key, 'attempts': 0, 'duplicate_of': orig, 'fp': fp, 'reason': None,
                   'analyzed_at': iso(self.now()), 'last_attempt_at': iso(self.now()), 'labels': None, 'dup_rule': rule}
      self.stats['duplicates'] += 1
      self.log('  %s: trùng nội dung với %s (%s), dùng lại kết quả, không gọi API' % (vid, orig, rule))
      self.save()
      return 'duplicate'
    if self.stop_reason:
      self._mark_pending(vid, key)
      return 'pending'
    attempts = (int((job or {}).get('attempts') or 0) if (job or {}).get('cache_key') == key else 0) + 1
    stamp = iso(self.now())
    base = {'cache_key': key, 'attempts': attempts, 'last_attempt_at': stamp, 'fp': fp, 'duplicate_of': None}
    try:
      record, windows, limited, fingerprint = self.analyse(video)
    except BudgetExhausted:
      self.stop_reason = self.stop_reason or 'max_calls'
      self._mark_pending(vid, key)
      return 'pending'
    except gemini.DailyQuotaExhausted as e:
      self.stop_reason = 'daily_quota'
      self.log('Dừng: %s. Các video còn lại giữ trạng thái pending.' % e)
      self._mark_pending(vid, key)
      return 'pending'
    except (gemini.AuthError, gemini.ConfigError) as e:
      self.stop_reason, self.exit_code = 'auth', 2
      self.log('Dừng: %s' % e)
      self._mark_pending(vid, key)
      return 'pending'
    except gemini.MediaBlocked as e:
      jobs[vid] = {**(job or {}), **base, 'status': 'blocked', 'reason': str(e.reason)[:240], 'analyzed_at': None, 'labels': None}
      self.stats['blocked'] += 1
      self.log('  %s: blocked (%s)' % (vid, e.reason))
      self.save()
      return 'blocked'
    except gemini.GeminiError as e:
      jobs[vid] = {**(job or {}), **base, 'status': 'failed', 'reason': ('Lỗi phân tích: %s' % e)[:240], 'analyzed_at': None, 'labels': None}
      self.stats['failed'] += 1
      self.log('  %s: failed (%s)' % (vid, e))
      self.save()
      return 'failed'
    except Exception as e:  # noqa: BLE001 - one bad video must not stop the batch
      jobs[vid] = {**(job or {}), **base, 'status': 'failed', 'reason': 'Lỗi nội bộ: %s' % e.__class__.__name__,
                   'analyzed_at': None, 'labels': None}
      self.stats['failed'] += 1
      self.log('  %s: failed (lỗi nội bộ %s: %s)' % (vid, e.__class__.__name__, gemini.redact(e)))
      self.save()
      return 'failed'
    c = rules.classify(record, limited)
    report = self.build_report(video, record, windows, c, fingerprint, stamp)
    self.store.reports['items'][vid] = report
    jobs[vid] = {**base, 'status': 'completed', 'reason': None, 'analyzed_at': stamp, 'limited_footage': limited,
                 'labels': {'game_type': c['game_type'], 'confidence': c['confidence'], 'footage_type': record['footage_type']},
                 'record': record, 'windows': windows}
    self.stats['completed'] += 1
    self.log('  %s: %s (%s, %s)' % (vid, c['game_type'], c['confidence'], record['footage_type']))
    self.save()
    return 'completed'

  def _mark_pending(self, vid, key):
    job = self.store.jobs.get(vid)
    if not job or job.get('status') != 'completed':
      self.store.jobs[vid] = {**(job or {}), 'status': 'pending', 'cache_key': (job or {}).get('cache_key') or key,
                              'attempts': (job or {}).get('attempts') or 0, 'reason': None, 'labels': None}
    self.stats['pending'] += 1

  # -- cross-video report
  def maybe_cross(self, top_ids):
    reports = self.store.reports['items']
    ids = []
    for vid in top_ids:
      job = self.store.jobs.get(vid) or {}
      if job.get('status') != 'completed':
        continue
      oid = job.get('duplicate_of') or vid
      if oid in reports and oid not in ids and (self.store.jobs.get(oid) or {}).get('status') == 'completed':
        ids.append(oid)
    old = self.store.reports.get('cross') or {}
    if len(ids) < 2 or set(ids) == set(old.get('video_ids') or []):
      return False
    if self.stop_reason in ('daily_quota', 'auth') or self.calls >= self.max_calls:
      self.log('Bỏ qua báo cáo cross-video (hết lượt gọi).')
      return False
    try:
      obj, _ = self.generate(xr.build_parts(reports, ids), sc.CROSS_SCHEMA, xr.CROSS_SYSTEM, media_resolution=None)
    except gemini.DailyQuotaExhausted as e:
      self.stop_reason = 'daily_quota'
      self.log('Không tạo được cross-video: %s' % e)
      return False
    except (gemini.GeminiError, BudgetExhausted) as e:
      self.log('Không tạo được cross-video: %s' % (e or 'hết lượt gọi'))
      return False
    cross = xr.assemble(obj, ids, self.model, iso(self.now()))
    if not cross:
      self.log('Cross-video trả về sai cấu trúc, giữ bản cũ.')
      return False
    self.store.reports['cross'] = cross
    self.cross_built = True
    self.save()
    return True

  def run(self, candidates, cross_ids, prune=True):
    for video, _ in candidates:
      job = self.store.jobs.get(video['id'])
      if not job:
        self.store.jobs[video['id']] = {'status': 'pending', 'cache_key': self.key(video['id']), 'attempts': 0,
                                        'reason': None, 'labels': None}
    if prune:
      keep = {v['id'] for v, _ in candidates}
      for vid in [k for k, j in self.store.jobs.items() if j.get('status') == 'pending' and k not in keep]:
        del self.store.jobs[vid]
    self.save()
    for video, group in candidates:
      self.log('[%s] %s %s' % (group, video['id'], str(video.get('title') or '')[:60]))
      self.process(video)
    self.maybe_cross(cross_ids)
    if not self.cross_built:
      self.save()


# ------------------------------------------------------------------ CLI
def build_parser():
  p = argparse.ArgumentParser(description='SCOUT: phân tích video game bằng Gemini (Lane B game type + Lane A v3.0 report)')
  p.add_argument('--state', default=str(STATE_FILE), help='data/state.json')
  p.add_argument('--out', default=str(OUT_DIR), help='thư mục kết quả (mặc định data/analysis)')
  p.add_argument('--config', default=str(CONFIG_FILE))
  p.add_argument('--dry-run', action='store_true', help='không gọi mạng: in danh sách ứng viên và việc sẽ làm')
  p.add_argument('--ids', help='phân tích đúng các id này (cách nhau bằng dấu phẩy)')
  p.add_argument('--model', help='ghi đè analysis.model')
  p.add_argument('--max-calls', type=int, help='số lượt gọi model tối đa trong lần chạy')
  p.add_argument('--force', action='store_true', help='phân tích lại kể cả khi đã có cache')
  p.add_argument('--list-models', action='store_true', help='liệt kê model mà key này dùng được')
  p.add_argument('--check-gemma', metavar='MODEL', help='gửi 1 yêu cầu ảnh (thumbnail inline) tới model Gemma và in kết quả thô')
  p.add_argument('--skip-without-key', action='store_true', help='không có key thì in thông báo và thoát 0 (dùng trong CI)')
  return p


def pick_ids(state, ids):
  want = [x.strip() for x in ids.split(',') if x.strip()]
  vids, _ = normalize_videos(state)
  by = {v.get('id'): v for v in vids}
  found = [(by[i], 'ids') for i in want if i in by]
  return found, [i for i in want if i not in by]


def describe(video, job, key, now, store, cfg, force):
  decision = dedup.decide(job, key, now, force, has_record=bool((job or {}).get('record')))
  if decision != 'run':
    return decision
  orig, rule = dedup.find_duplicate(video['id'], dedup.fingerprint(video), store.originals())
  if orig and not force:
    return 'duplicate_of %s (%s)' % (orig, rule)
  if video.get('platform') == 'youtube':
    return 'call (YouTube URL)'
  try:
    media.check_downloadable(video)
    return 'call (yt-dlp + ffmpeg + File API)'
  except gemini.MediaBlocked as e:
    return 'blocked: %s' % e.reason


def dry_run(args, cfg, state, candidates, store, model, max_calls, now):
  key_present = bool(gemini.load_api_key())
  print('SCOUT analyzer --dry-run (không gọi mạng). model=%s prompt=%s classifier=%s max_calls=%d rpm=%s key=%s' % (
    model, PROMPT_VERSION, CLASSIFIER_VERSION, max_calls, cfg.get('rpm'), 'có' if key_present else 'chưa có'))
  print('REF=%s (state.updated_at=%s)' % (iso(datetime.fromtimestamp(ref_ms(state, now) / 1000, timezone.utc)), state.get('updated_at')))
  would = 0
  for n, (v, group) in enumerate(candidates, 1):
    key = dedup.cache_key(v['id'], model, PROMPT_VERSION, CLASSIFIER_VERSION)
    d = describe(v, store.jobs.get(v['id']), key, now, store, cfg, args.force)
    if d.startswith('call'):
      would += 1
      if would > max_calls:
        d = 'pending (vượt max_calls)'
    wins, limited = media.windows_for(v, cfg)
    print('%3d [%s] %-24s %-8s views=%-10d dur=%-6s win=%s%s  -> %s' % (
      n, group, v['id'], v['platform'], int(v.get('views') or 0), v.get('duration_seconds'),
      '+'.join('%d-%d' % (s, e) for s, e in wins), ' limited' if limited else '', d))
  print('Tổng: %d ứng viên, %d cần gọi model (giới hạn %d lượt/lần chạy, chưa tính lượt thử lại và báo cáo cross-video).' % (
    len(candidates), would, max_calls))
  return 0


def check_gemma(client, model, candidates):
  thumb = next((v.get('thumbnail') for v, _ in candidates if str(v.get('thumbnail') or '').startswith('https://')), None)
  if not thumb:
    print('Không có thumbnail để thử.')
    return 2
  img = fetch_bytes(thumb)
  if not img:
    print('Không tải được thumbnail %s' % gemini.safe_url(thumb))
    return 0
  mime = 'image/png' if img[:4] == b'\x89PNG' else 'image/webp' if img[8:12] == b'WEBP' else 'image/jpeg'
  body = {'contents': [{'role': 'user', 'parts': [
    {'inline_data': {'mime_type': mime, 'data': base64.b64encode(img).decode('ascii')}},
    {'text': 'Mô tả ngắn gọn bằng tiếng Việt những gì nhìn thấy trong hình này.'}]}],
    'generationConfig': {'temperature': 0.2}}
  status, text = client.raw_generate(model, body)
  print('check-gemma model=%s image=%s (%d bytes, %s)' % (model, gemini.safe_url(thumb), len(img), mime))
  print('HTTP status: %s' % status)
  print(text[:4000])
  return 0


def main(argv=None, *, client_factory=None, now=None, sleep=time.sleep, clock=time.monotonic, log=None,
         local_media=media.local_media, fetch=fetch_bytes):
  args = build_parser().parse_args(argv)
  now = now or utcnow
  started, t0 = now(), clock()
  cfg = load_config(args.config)
  model = gemini.model_path(args.model or cfg['model'])[len('models/'):]
  max_calls = args.max_calls if args.max_calls is not None else int(cfg['max_calls'])
  state = read_json(args.state, None)
  if not isinstance(state, dict):
    print('Không đọc được %s' % args.state, file=sys.stderr)
    return 2
  if args.ids:
    candidates, missing = pick_ids(state, args.ids)
    for i in missing:
      print('Không tìm thấy id trong state: %s' % i, file=sys.stderr)
    if not candidates:
      return 2
  else:
    candidates = select_candidates(state, now(), int(cfg['top_n']))
  store = Store(args.out, visible_ids=[v.get('id') for v in state.get('videos') or [] if isinstance(v, dict) and v.get('id')])
  if args.dry_run:
    return dry_run(args, cfg, state, candidates, store, model, max_calls, now())

  key = gemini.load_api_key()
  if not key:
    print(NO_KEY_MSG, file=sys.stderr if not args.skip_without_key else sys.stdout)
    return 0 if args.skip_without_key else 2
  logf = log or (lambda m, _k=key: print(gemini.redact(m, _k), file=sys.stderr, flush=True))  # bind now: `key` is deleted below
  factory = client_factory or (lambda k: gemini.Client(k, sleep=sleep, clock=clock, log=logf))
  client = factory(key)
  del key
  try:
    if args.list_models:
      for m in client.list_models():
        if 'generateContent' in (m.get('supportedGenerationMethods') or []):
          print('%-50s in=%-8s out=%-6s %s' % (m.get('name'), m.get('inputTokenLimit'), m.get('outputTokenLimit'), m.get('displayName', '')))
      return 0
    if args.check_gemma:
      return check_gemma(client, args.check_gemma, candidates)
    if not client.find_model(model):
      print('Model "%s" không có trong danh sách model của key này (chạy --list-models để chọn ID đúng).' % model, file=sys.stderr)
      return 2
  except (gemini.AuthError, gemini.ConfigError) as e:
    print('Lỗi cấu hình Gemini: %s' % gemini.redact(e), file=sys.stderr)
    return 2
  except gemini.GeminiError as e:
    print('Không liên lạc được Gemini: %s' % gemini.redact(e), file=sys.stderr)
    return 0

  ffmpeg = media.find_binary('SCOUT_FFMPEG', 'ffmpeg')
  an = Analyzer(cfg, store, client, model=model, max_calls=max_calls, force=args.force, now=now, sleep=sleep, clock=clock,
                log=logf, local_media=local_media, fetch=fetch, ffmpeg=ffmpeg)
  cross_ids = [v['id'] for v in rank_list(state, '7d', now())[:int(cfg['top_n'])]]
  try:
    an.run(candidates, cross_ids, prune=not args.ids)
  finally:
    counts = store.index.get('counts') or {}
    usage = getattr(client, 'usage', {}) or {}
    last = {'schema': 1, 'started_at': iso(started), 'finished_at': iso(now()), 'duration_s': round(clock() - t0, 1),
            'model': model, 'prompt_version': PROMPT_VERSION, 'classifier_version': CLASSIFIER_VERSION,
            'candidates': len(candidates), 'counts': counts, 'this_run': an.stats,
            'cache_hits': an.stats['cache_hits'], 'duplicates': an.stats['duplicates'],
            'model_calls': an.calls, 'requests': getattr(client, 'requests', an.calls),
            'prompt_tokens': usage.get('promptTokenCount', 0), 'candidate_tokens': usage.get('candidatesTokenCount', 0),
            'total_tokens': usage.get('totalTokenCount', 0), 'cross_built': an.cross_built, 'stopped': an.stop_reason}
    atomic_json(store.last_run_path, last)
  s = an.stats
  print('SCOUT analyzer: %d ứng viên | mới: %d completed, %d blocked, %d failed | %d pending | cache %d | trùng %d | '
        '%d lượt gọi model, %d request | token %s/%s | cross %s | %s%s' % (
          len(candidates), s['completed'], s['blocked'], s['failed'], counts.get('pending', 0), s['cache_hits'], s['duplicates'],
          an.calls, last['requests'], last['prompt_tokens'], last['candidate_tokens'], 'mới' if an.cross_built else 'giữ nguyên',
          '%.0f s' % last['duration_s'], (' | dừng: ' + an.stop_reason) if an.stop_reason else ''))
  return an.exit_code


if __name__ == '__main__':
  sys.exit(main())
