"""Analysis windows + local media preparation for non-YouTube platforms.

YouTube videos are passed to Gemini by public URL (no download). bilibili / AcFun / CHZZK
videos are downloaded with yt-dlp (≤480p), trimmed with ffmpeg to the analysis windows and
uploaded through the File API. Temp files are always deleted.
"""
import contextlib
import hashlib
import os
import re
import shutil
import subprocess
import tempfile
from pathlib import Path

from .gemini import MediaBlocked, redact

DEFAULT_WINDOWS = {'head_s': 180, 'mid_span_s': 120}
SECRET_ENV = ('GEMINI_API_KEY', 'SCOUT_YOUTUBE_API_KEY', 'YOUTUBE_API_KEY')


def child_env(env=None):
  """Environment for yt-dlp / ffmpeg without any API key."""
  env = dict(os.environ if env is None else env)
  for k in SECRET_ENV:
    env.pop(k, None)
  return env
SHORT_FOOTAGE_S = 15


def plan_windows(duration, *, threshold=600, max_total=None, head_s=180, mid_span_s=120):
  """Return (windows, limited_footage). Windows are [start_s, end_s] in ORIGINAL seconds.

  - unknown duration: first ``head_s`` seconds, limited;
  - duration ≤ threshold (and ≤ max_total when given): whole video;
  - otherwise: [0, head_s] + [mid − span/2, mid + span/2], overlaps merged, limited.
  - under 15 s of video is also flagged limited.
  ``max_total`` applies to downloaded media (config ``max_trim_s``): a 500 s bilibili video
  is windowed even though it is under the 600 s threshold used for YouTube URLs.
  """
  try:
    d = float(duration) if duration is not None else None
  except (TypeError, ValueError):
    d = None
  if not d or d <= 0:
    return [[0, int(max_total or head_s)]], True
  d = int(round(d))
  whole_ok = d <= threshold and (max_total is None or d <= max_total)
  if whole_ok:
    return [[0, d]], d < SHORT_FOOTAGE_S
  half = mid_span_s / 2
  mid = d / 2
  wins = [[0, min(head_s, d)], [max(0, int(mid - half)), min(d, int(mid + half))]]
  merged = []
  for s, e in sorted(wins):
    if merged and s <= merged[-1][1]:
      merged[-1][1] = max(merged[-1][1], e)
    else:
      merged.append([s, e])
  if max_total:
    total, out = 0, []
    for s, e in merged:
      room = max_total - total
      if room <= 0:
        break
      out.append([s, min(e, s + room)])
      total += out[-1][1] - s
    merged = out
  return merged, True


def windows_for(video, cfg):
  w = {**DEFAULT_WINDOWS, **(cfg.get('windows') or {})}
  is_youtube = video.get('platform') == 'youtube'
  return plan_windows(video.get('duration_seconds'), threshold=int(cfg.get('long_video_threshold_s', 600)),
                      max_total=None if is_youtube else int(cfg.get('max_trim_s', 300)),
                      head_s=int(w['head_s']), mid_span_s=int(w['mid_span_s']))


def youtube_url(video):
  vid = video.get('video_id')
  if not vid and str(video.get('id', '')).startswith('yt-'):
    vid = video['id'][3:]
  if vid and re.fullmatch(r'[A-Za-z0-9_-]{6,20}', vid):
    return 'https://www.youtube.com/watch?v=' + vid
  return video.get('url') or ''


def is_chzzk_clip(url):
  return bool(re.search(r'chzzk\.naver\.com/(?:[^?#]*/)?clips?/', str(url or ''), re.I))


def find_binary(env_name, name, env=None):
  env = os.environ if env is None else env
  p = (env.get(env_name) or '').strip()
  if p:
    return p if (os.path.isfile(p) and os.access(p, os.X_OK)) else None
  return shutil.which(name)


def check_downloadable(video, env=None):
  """Fast offline checks. Raises MediaBlocked; returns (ytdlp, ffmpeg) paths otherwise."""
  url = video.get('url') or ''
  if video.get('platform') == 'chzzk' and is_chzzk_clip(url):
    raise MediaBlocked('CHZZK clip không hỗ trợ tải')
  if not url.startswith(('https://', 'http://')):
    raise MediaBlocked('Không có URL video hợp lệ')
  ytdlp = find_binary('SCOUT_YTDLP', 'yt-dlp', env)
  ffmpeg = find_binary('SCOUT_FFMPEG', 'ffmpeg', env)
  missing = [n for n, p in (('yt-dlp', ytdlp), ('ffmpeg', ffmpeg)) if not p]
  if missing:
    raise MediaBlocked('Máy chạy thiếu %s nên không tải được video %s' % (' và '.join(missing), video.get('platform')))
  return ytdlp, ffmpeg


def _short_err(proc_err):
  lines = [l.strip() for l in (proc_err or '').splitlines() if l.strip()]
  err = next((l for l in lines if 'ERROR' in l), lines[-1] if lines else '')
  return redact(err)[:200]


def _run(run, cmd, timeout):
  try:
    return run(cmd, capture_output=True, text=True, timeout=timeout, env=child_env())
  except subprocess.TimeoutExpired:
    raise MediaBlocked('Hết thời gian khi xử lý video (%s)' % Path(cmd[0]).name) from None
  except OSError as e:
    raise MediaBlocked('Không chạy được %s (%s)' % (Path(cmd[0]).name, e.__class__.__name__)) from None


@contextlib.contextmanager
def local_media(video, windows, *, env=None, run=subprocess.run, timeout=900, max_filesize='400M', tmp_root=None):
  """Yield [(path, [start_s, end_s]), …] trimmed mp4 files (one per window). Always cleans up."""
  ytdlp, ffmpeg = check_downloadable(video, env)
  tmp = Path(tempfile.mkdtemp(prefix='scout-media-', dir=tmp_root))
  try:
    whole = len(windows) == 1 and windows[0][0] == 0 and video.get('duration_seconds') and windows[0][1] >= int(video['duration_seconds'])
    out = []
    for i, (s, e) in enumerate(windows):
      src_tpl = str(tmp / ('src%d.%%(ext)s' % i))
      cmd = [ytdlp, '--no-playlist', '--no-progress', '--quiet', '--no-warnings', '--no-part',
             '--socket-timeout', '30', '--max-filesize', max_filesize, '--ffmpeg-location', ffmpeg,
             '-f', 'bv*[height<=480]+ba/b[height<=480]/wv*+wa/w', '--merge-output-format', 'mp4', '-o', src_tpl]
      if not whole:
        cmd += ['--download-sections', '*%d-%d' % (s, e)]
      cmd.append(video['url'])
      p = _run(run, cmd, timeout)
      srcs = sorted(tmp.glob('src%d.*' % i))
      if p.returncode != 0 or not srcs:
        raise MediaBlocked('yt-dlp không tải được video: %s' % (_short_err(p.stderr) or 'mã lỗi %s' % p.returncode))
      dst = tmp / ('win%d.mp4' % i)
      length = max(1, int(e - s))
      offset = s if whole else 0
      cmd = [ffmpeg, '-nostdin', '-hide_banner', '-loglevel', 'error', '-y', '-ss', str(offset), '-i', str(srcs[0]),
             '-t', str(length), '-vf', "scale=-2:'min(480,ih)'", '-c:v', 'libx264', '-preset', 'veryfast',
             '-crf', '30', '-c:a', 'aac', '-b:a', '64k', '-movflags', '+faststart', str(dst)]
      p = _run(run, cmd, timeout)
      if p.returncode != 0 or not dst.exists() or dst.stat().st_size == 0:
        raise MediaBlocked('ffmpeg không cắt được video: %s' % (_short_err(p.stderr) or 'mã lỗi %s' % p.returncode))
      for f in srcs:
        f.unlink(missing_ok=True)
      out.append((dst, [s, e]))
      if whole:
        break
    yield out
  finally:
    shutil.rmtree(tmp, ignore_errors=True)


def file_fingerprint(paths):
  h = hashlib.sha256()
  for p in paths:
    with open(p, 'rb') as f:
      for chunk in iter(lambda: f.read(1 << 20), b''):
        h.update(chunk)
  return 'sha256:' + h.hexdigest()[:32]


def url_fingerprint(video):
  raw = '%s|%s|%s' % (video.get('platform'), youtube_url(video) if video.get('platform') == 'youtube' else video.get('url'),
                      video.get('duration_seconds'))
  return 'url:' + hashlib.sha256(raw.encode('utf-8')).hexdigest()[:32]
