"""Versioned cache decisions + near-duplicate detection.

Cache key = video id + model + prompt_version + classifier_version. A completed result is never
re-analysed unless that key changes or ``--force`` is given. When only the classifier version
changed and the raw observation record is stored, the video is re-classified offline (no call).

Retry policy: ``blocked`` at most once per day (≥20 h apart, tolerant of cron jitter); ``failed`` retried on the next run, up to
MAX_ATTEMPTS attempts in total (reset when the key changes).

Near-duplicates (re-uploads, the same ad cut several times) reuse the original's analysis:
(a) normalised title equal AND |duration diff| ≤ 2 s, or (b) thumbnail dHash Hamming ≤ 4 AND
|duration diff| ≤ 2 s. A duplicate gets ``duplicate_of`` and the original's labels, with no API
call. Near-identical ad variants are therefore NOT counted as independent evidence: they do not
raise confidence, and only originals enter the cross-video report.
"""
import re
import subprocess
import unicodedata
from datetime import datetime, timedelta, timezone

from .media import child_env

MAX_ATTEMPTS = 3
BLOCKED_RETRY = timedelta(hours=20)  # 'once per day' with slack for cron jitter
DURATION_TOL_S = 2
DHASH_MAX_DIST = 4
MIN_TITLE_LEN = 6


def cache_key(video_id, model, prompt_version, classifier_version):
  return '|'.join(str(x) for x in (video_id, model, prompt_version, classifier_version))


def _parse(ts):
  try:
    return datetime.fromisoformat(str(ts).replace('Z', '+00:00')).astimezone(timezone.utc)
  except (TypeError, ValueError):
    return None


def decide(job, key, now, force=False, has_record=False):
  """What to do with one video: 'cached' | 'reclassify' | 'run' | 'skip_blocked' | 'skip_failed'."""
  if force or not job:
    return 'run'
  status = job.get('status')
  same_key = job.get('cache_key') == key
  if status == 'completed':
    if same_key:
      return 'cached'
    old = str(job.get('cache_key') or '').split('|')
    new = key.split('|')
    if has_record and len(old) == 4 and old[:3] == new[:3]:
      return 'reclassify'
    return 'run'
  if status == 'blocked':  # media problems do not depend on the model/prompt: the daily rule always applies
    last = _parse(job.get('last_attempt_at'))
    return 'run' if last is None or now - last >= BLOCKED_RETRY else 'skip_blocked'
  if status == 'failed':
    if not same_key:
      return 'run'
    return 'run' if int(job.get('attempts') or 0) < MAX_ATTEMPTS else 'skip_failed'
  return 'run'


def normalize_title(title):
  """Lowercase, drop hashtags, emoji, punctuation and whitespace. Letters/digits of any script stay."""
  t = unicodedata.normalize('NFKC', str(title or '')).casefold()
  t = re.sub(r'#\S+', ' ', t)
  return ''.join(ch for ch in t if unicodedata.category(ch)[0] in 'LN')


def _dur(x):
  try:
    return float(x)
  except (TypeError, ValueError):
    return None


def durations_close(a, b, tol=DURATION_TOL_S):
  a, b = _dur(a), _dur(b)
  return a is not None and b is not None and abs(a - b) <= tol


def hamming(a, b):
  return bin(int(a) ^ int(b)).count('1')


def dhash_from_gray(pixels):
  """64-bit difference hash from 9x8 grayscale bytes (row-major, 72 bytes)."""
  if len(pixels) < 72:
    raise ValueError('need 72 bytes')
  h = 0
  for row in range(8):
    for col in range(8):
      h = (h << 1) | (1 if pixels[row * 9 + col] > pixels[row * 9 + col + 1] else 0)
  return h


def dhash_image(image_bytes, ffmpeg, run=subprocess.run, timeout=30):
  """Pipe an image through ffmpeg to 9x8 gray raw. Returns int or None (silently) on any failure."""
  if not ffmpeg or not image_bytes:
    return None
  try:
    p = run([ffmpeg, '-nostdin', '-hide_banner', '-loglevel', 'error', '-i', 'pipe:0', '-vf', 'scale=9:8,format=gray',
             '-frames:v', '1', '-f', 'rawvideo', 'pipe:1'], input=image_bytes, capture_output=True, timeout=timeout,
            env=child_env())
  except (OSError, subprocess.SubprocessError):
    return None
  if p.returncode != 0 or len(p.stdout or b'') < 72:
    return None
  return dhash_from_gray(p.stdout[:72])


def fingerprint(video, dhash=None):
  return {'title_norm': normalize_title(video.get('title')), 'duration': _dur(video.get('duration_seconds')),
          'dhash': ('%016x' % dhash) if dhash is not None else None}


def find_duplicate(video_id, fp, originals):
  """``originals``: {id: fingerprint} of completed, non-duplicate analyses. Returns (id, rule) or (None, None)."""
  for oid, ofp in originals.items():
    if oid == video_id or not ofp:
      continue
    if not durations_close(fp.get('duration'), ofp.get('duration')):
      continue
    t = fp.get('title_norm') or ''
    if len(t) >= MIN_TITLE_LEN and t == ofp.get('title_norm'):
      return oid, 'title'
    a, b = fp.get('dhash'), ofp.get('dhash')
    if a and b and hamming(int(a, 16), int(b, 16)) <= DHASH_MAX_DIST:
      return oid, 'dhash'
  return None, None
