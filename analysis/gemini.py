"""Minimal stdlib REST client for the Google Gemini API (v1beta).

Security rules (tested in tests/test_analysis.py):
- the API key is sent ONLY as the ``x-goog-api-key`` header, never in a URL;
- every exception message and log line goes through ``redact()``;
- the key is never sent to a host other than ``API_HOST`` (the resumable upload URL is checked).
"""
import http.client
import json
import os
import random
import re
import socket
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

API_HOST = 'generativelanguage.googleapis.com'
API_BASE = 'https://' + API_HOST
API_VERSION = 'v1beta'
KEY_ENV = 'GEMINI_API_KEY'
KEY_FILE = Path.home() / '.scout_global' / 'gemini_api_key'
USER_AGENT = 'SCOUT-Analyzer/1.0 (stdlib)'
MAX_BODY = 20_000_000


# ---------------------------------------------------------------- exceptions
class GeminiError(Exception):
  """Base class. ``str(e)`` is always redacted and safe to log or store."""


class ConfigError(GeminiError):
  """Missing key, unknown model, bad configuration. Analyzer exits 2."""


class AuthError(GeminiError):
  """API key rejected (401/403 about the key). Stops the run."""


class RetryableError(GeminiError):
  """5xx, timeouts, connection resets, per-minute 429 (after retries are exhausted)."""
  def __init__(self, message, retry_delay=None):
    super().__init__(message)
    self.retry_delay = retry_delay


class RateLimited(RetryableError):
  """HTTP 429 that is NOT a per-day quota (RPM/TPM)."""


class DailyQuotaExhausted(GeminiError):
  """HTTP 429 about a per-day quota: stop the batch, leave the rest pending."""


class MediaBlocked(GeminiError):
  """The video cannot be read (private, removed, unsupported, download refused...)."""
  def __init__(self, reason):
    super().__init__(reason)
    self.reason = reason


class RequestFailed(GeminiError):
  """Other 4xx or an unusable response."""
  def __init__(self, message, status=None):
    super().__init__(message)
    self.status = status


class InvalidOutput(GeminiError):
  """The model answered but the text is not the JSON we asked for."""


# ---------------------------------------------------------------- key + redaction
def load_api_key(env=None, key_file=None):
  """Env ``GEMINI_API_KEY`` first, else ``~/.scout_global/gemini_api_key``. '' when absent."""
  env = os.environ if env is None else env
  key = (env.get(KEY_ENV) or '').strip()
  if key:
    return key
  path = Path(key_file) if key_file else KEY_FILE
  try:
    return path.read_text(encoding='utf-8').strip()
  except (OSError, UnicodeDecodeError):
    return ''


_KEYLIKE = re.compile(r'(?:AIza[0-9A-Za-z_\-]{20,}|AQ\.[0-9A-Za-z_\-.]{20,})')  # classic and newer "AQ." key formats
_KEYPARAM = re.compile(r'(?i)((?:api_?)?key=)[^&\s\'"]+')


def redact(text, secret=None):
  msg = str(text)
  if secret:
    msg = msg.replace(secret, '[redacted]')
  msg = _KEYPARAM.sub(r'\1[redacted]', msg)
  return _KEYLIKE.sub('[redacted]', msg)


def safe_url(url):
  p = urllib.parse.urlsplit(url)
  return p.scheme + '://' + p.netloc + p.path


def model_path(model):
  model = str(model or '').strip()
  return model if model.startswith('models/') else 'models/' + model


# ---------------------------------------------------------------- error mapping
_BLOCK_WORDS = re.compile(
  r'(private|unavailable|not available|no longer available|unsupported|not supported|'
  r'cannot (?:be )?(?:access|process|fetch|read|download)|could not (?:access|fetch|process|read|download)|'
  r'failed to (?:fetch|download|process|read)|has been removed|removed|restricted|age[- ]?restricted|'
  r'unlisted|copyright|blocked)', re.I)
_MEDIA_WORDS = re.compile(r'(video|file|media|uri|url|youtube|mime)', re.I)
_KEY_WORDS = re.compile(r'(api[_ ]?key|API_KEY_INVALID|credential|unregistered callers|permission denied on resource project)', re.I)
_DELAY = re.compile(r'^\s*([0-9]+(?:\.[0-9]+)?)\s*s\s*$')


def _parse_error_body(raw):
  try:
    obj = json.loads(raw.decode('utf-8', 'replace'))
  except (ValueError, AttributeError):
    return {}, (raw or b'').decode('utf-8', 'replace')[:300] if isinstance(raw, bytes) else ''
  err = obj.get('error') if isinstance(obj, dict) else None
  if not isinstance(err, dict):
    return {}, ''
  return err, str(err.get('message') or '')


def _retry_delay(err):
  for d in err.get('details') or []:
    if isinstance(d, dict) and str(d.get('@type', '')).endswith('google.rpc.RetryInfo'):
      m = _DELAY.match(str(d.get('retryDelay') or ''))
      if m:
        return float(m.group(1))
  return None


def _is_daily(err, message):
  for d in err.get('details') or []:
    if isinstance(d, dict) and str(d.get('@type', '')).endswith('google.rpc.QuotaFailure'):
      for v in d.get('violations') or []:
        text = ' '.join(str(v.get(k) or '') for k in ('quotaId', 'quotaMetric', 'description', 'subject'))
        if re.search(r'per ?day|perday|daily', text, re.I):
          return True
  return bool(re.search(r'per ?day|perday|daily', message, re.I))


def map_http_error(status, raw_body, secret=None):
  """HTTP status + body -> typed exception (redacted). Pure, for tests."""
  err, message = _parse_error_body(raw_body)
  short = redact(re.sub(r'\s+', ' ', message).strip()[:300], secret)
  label = 'HTTP %s%s' % (status, (': ' + short) if short else '')
  if status == 429:
    if _is_daily(err, message):
      return DailyQuotaExhausted('Hết hạn mức theo ngày của Gemini (%s)' % label)
    return RateLimited(label, retry_delay=_retry_delay(err))
  if status >= 500 or status == 408:
    return RetryableError(label)
  if status in (400, 403, 404) and _BLOCK_WORDS.search(message) and _MEDIA_WORDS.search(message) and not _KEY_WORDS.search(message):
    return MediaBlocked('Model không đọc được video (%s)' % label)
  if status in (401, 403) or (status == 400 and _KEY_WORDS.search(message)):
    return AuthError('API key bị từ chối (%s)' % label)
  return RequestFailed(label, status=status)


# ---------------------------------------------------------------- transport
class NoRedirect(urllib.request.HTTPRedirectHandler):
  """Refuse every redirect: urllib would otherwise copy the x-goog-api-key header to the new host."""
  def redirect_request(self, req, fp, code, msg, headers, newurl):
    return None


def build_opener(*handlers):
  """Opener without redirect following (extra handlers are for tests)."""
  return urllib.request.build_opener(NoRedirect, *handlers)


# ---------------------------------------------------------------- client
class Client:
  def __init__(self, api_key, *, base=API_BASE, urlopen=None, sleep=time.sleep, clock=time.monotonic,
               max_tries=3, timeout=180, backoff_base=2.0, max_sleep=90.0, log=None):
    if not api_key:
      raise ConfigError('Thiếu GEMINI_API_KEY')
    self._key = api_key
    self.base = base.rstrip('/')
    self._urlopen = urlopen or build_opener().open
    self.sleep = sleep
    self.clock = clock
    self.max_tries = max(1, int(max_tries))
    self.timeout = timeout
    self.backoff_base = backoff_base
    self.max_sleep = max_sleep
    self._log = log
    self.requests = 0          # every HTTP request sent
    self.generate_calls = 0    # generateContent requests (quota-relevant)
    self.usage = {'promptTokenCount': 0, 'candidatesTokenCount': 0, 'totalTokenCount': 0}

  # -- plumbing
  def log(self, msg):
    if self._log:
      self._log(redact(msg, self._key))

  def redact(self, text):
    return redact(text, self._key)

  def _url(self, path, query=None):
    url = path if path.startswith('https://') else '%s/%s/%s' % (self.base, API_VERSION, path.lstrip('/'))
    if query:
      url += ('&' if '?' in url else '?') + urllib.parse.urlencode(query)
    return url

  def _check_host(self, url):
    """The key only ever goes to https://<API host> (also for resumable upload URLs)."""
    u, b = urllib.parse.urlsplit(url), urllib.parse.urlsplit(self.base)
    if u.scheme != 'https' or b.scheme != 'https' or u.netloc != b.netloc:
      raise RequestFailed('Từ chối gửi key tới %s://%s' % (u.scheme, u.netloc))

  def _send_once(self, method, url, body=None, headers=None):
    """One HTTP request. Returns (status, headers, bytes). Raises typed errors."""
    self._check_host(url)
    h = {'User-Agent': USER_AGENT, 'x-goog-api-key': self._key}
    h.update(headers or {})
    data = body
    if isinstance(body, (dict, list)):
      data = json.dumps(body, ensure_ascii=False).encode('utf-8')
      h.setdefault('Content-Type', 'application/json; charset=utf-8')
    req = urllib.request.Request(url, data=data, headers=h, method=method)
    self.requests += 1
    try:
      with self._urlopen(req, timeout=self.timeout) as r:
        status = getattr(r, 'status', 200)
        rh = dict(r.headers.items()) if getattr(r, 'headers', None) is not None else {}
        raw = r.read(MAX_BODY)
    except urllib.error.HTTPError as e:
      try:
        raw = e.read(200_000) if e.fp is not None else b''
      except Exception:  # noqa: BLE001 - body is best-effort
        raw = b''
      finally:
        e.close()
      raise map_http_error(e.code, raw, self._key) from None
    except (TimeoutError, socket.timeout) as e:
      raise RetryableError('Hết thời gian chờ %s (%s)' % (safe_url(url), e.__class__.__name__)) from None
    except urllib.error.URLError as e:
      raise RetryableError('Lỗi mạng %s: %s' % (safe_url(url), self.redact(getattr(e, 'reason', e)))) from None
    except (ConnectionError, http.client.HTTPException, OSError) as e:
      raise RetryableError('Lỗi kết nối %s: %s' % (safe_url(url), e.__class__.__name__)) from None
    if status >= 400:
      raise map_http_error(status, raw, self._key)
    return status, rh, raw

  def _send(self, method, url, body=None, headers=None, retry=True):
    """With bounded exponential backoff (max ``max_tries`` attempts) for retryable errors."""
    attempt = 0
    while True:
      attempt += 1
      try:
        return self._send_once(method, url, body=body, headers=headers)
      except RetryableError as e:
        if not retry or attempt >= self.max_tries:
          raise
        wait = self.backoff_base * (2 ** (attempt - 1)) + random.uniform(0, 0.5)
        if e.retry_delay is not None:
          wait = max(wait, e.retry_delay + 0.5)
        wait = min(wait, self.max_sleep)
        self.log('Gemini: %s, thử lại sau %.0f s (lần %d/%d)' % (e, wait, attempt + 1, self.max_tries))
        self.sleep(wait)

  def _json(self, method, path, body=None, query=None, headers=None, retry=True):
    _, _, raw = self._send(method, self._url(path, query), body=body, headers=headers, retry=retry)
    if not raw:
      return {}
    try:
      return json.loads(raw.decode('utf-8'))
    except (UnicodeDecodeError, ValueError):
      raise RequestFailed('Phản hồi không phải JSON từ %s' % safe_url(self._url(path))) from None

  # -- models
  def list_models(self):
    """All models visible to this key: [{'name': 'models/…', 'supportedGenerationMethods': […], …}]."""
    out, token = [], None
    for _ in range(20):
      q = {'pageSize': 1000}
      if token:
        q['pageToken'] = token
      obj = self._json('GET', 'models', query=q)
      out.extend(m for m in obj.get('models') or [] if isinstance(m, dict))
      token = obj.get('nextPageToken')
      if not token:
        break
    return out

  def find_model(self, model, models=None):
    """The model entry if it exists and supports generateContent, else None."""
    want = model_path(model)
    for m in models if models is not None else self.list_models():
      if m.get('name') == want:
        methods = m.get('supportedGenerationMethods') or []
        return m if (not methods or 'generateContent' in methods) else None
    return None

  # -- generation
  def generate(self, model, parts, schema=None, *, system=None, temperature=0.2,
               media_resolution='MEDIA_RESOLUTION_LOW', max_output_tokens=None, json_output=True):
    """POST models/{model}:generateContent. Returns (parsed JSON or text, usageMetadata)."""
    gc = {'temperature': temperature}
    if json_output:
      gc['responseMimeType'] = 'application/json'
      if schema and not getattr(self, 'schema_in_prompt', False):
        gc['responseSchema'] = schema
      elif schema:
        # The serving side rejects large constrained schemas ("too many states"); describe the
        # schema in the instructions instead. analysis/validate.py still enforces it strictly.
        system = (system or '') + '\n\nTrả về DUY NHẤT một object JSON đúng theo JSON schema sau (không thêm khoá khác):\n' + json.dumps(schema, ensure_ascii=False)
    if media_resolution:
      gc['mediaResolution'] = media_resolution
    if max_output_tokens:
      gc['maxOutputTokens'] = int(max_output_tokens)
    body = {'contents': [{'role': 'user', 'parts': parts}], 'generationConfig': gc}
    if system:
      body['systemInstruction'] = {'parts': [{'text': system}]}
    self.generate_calls += 1
    try:
      obj = self._json('POST', model_path(model) + ':generateContent', body=body)
    except RequestFailed as e:
      if schema and json_output and 'responseSchema' in gc and 'too many states' in str(e):
        self.schema_in_prompt = True  # sticky for the rest of the run
        self.log('responseSchema bị từ chối (quá phức tạp); chuyển sang mô tả schema trong prompt.')
        return self.generate(model, parts, schema, system=system, temperature=temperature,
                             media_resolution=media_resolution, max_output_tokens=max_output_tokens, json_output=json_output)
      raise
    usage = obj.get('usageMetadata') or {}
    for k in self.usage:
      try:
        self.usage[k] += int(usage.get(k) or 0)
      except (TypeError, ValueError):
        pass
    text = response_text(obj)
    if not json_output:
      return text, usage
    try:
      return json.loads(text), usage
    except ValueError:
      raise InvalidOutput('Model trả về JSON không hợp lệ (%d ký tự)' % len(text)) from None

  def raw_generate(self, model, body):
    """One unretried request; returns (status, redacted body text). For --check-gemma only."""
    url = self._url(model_path(model) + ':generateContent')
    try:
      status, _, raw = self._send_once('POST', url, body=body)
      return status, self.redact(raw.decode('utf-8', 'replace'))
    except GeminiError as e:
      return getattr(e, 'status', None) or 'error', self.redact(e)

  # -- File API
  def upload_file(self, path, mime_type='video/mp4', display_name=None):
    """Resumable upload to /upload/v1beta/files. Returns the File resource dict."""
    path = Path(path)
    size = path.stat().st_size
    start_url = '%s/upload/%s/files' % (self.base, API_VERSION)
    headers = {'X-Goog-Upload-Protocol': 'resumable', 'X-Goog-Upload-Command': 'start',
               'X-Goog-Upload-Header-Content-Length': str(size), 'X-Goog-Upload-Header-Content-Type': mime_type}
    _, rh, _ = self._send('POST', start_url, body={'file': {'display_name': display_name or path.name}}, headers=headers)
    upload_url = next((v for k, v in rh.items() if k.lower() == 'x-goog-upload-url'), None)
    if not upload_url:
      raise RequestFailed('File API không trả về upload URL')
    self._check_host(upload_url)
    data = path.read_bytes()
    _, _, raw = self._send('POST', upload_url, body=data, retry=False, headers={
      'Content-Length': str(size), 'X-Goog-Upload-Offset': '0', 'X-Goog-Upload-Command': 'upload, finalize'})
    try:
      obj = json.loads(raw.decode('utf-8'))
    except (UnicodeDecodeError, ValueError):
      raise RequestFailed('File API trả về dữ liệu không hợp lệ') from None
    f = obj.get('file') or obj
    if not f.get('name'):
      raise RequestFailed('File API không trả về tên file')
    return f

  def wait_active(self, name, timeout=300, poll=5):
    deadline = self.clock() + timeout
    while True:
      f = self._json('GET', name)
      state = f.get('state')
      if state == 'ACTIVE':
        return f
      if state == 'FAILED':
        raise MediaBlocked('File API xử lý video thất bại')
      if self.clock() >= deadline:
        raise RetryableError('File API chưa xử lý xong video sau %d s' % timeout)
      self.sleep(poll)

  def delete_file(self, name):
    try:
      self._send('DELETE', self._url(name), retry=False)
      return True
    except GeminiError as e:
      self.log('Không xoá được file tạm trên File API: %s' % e)
      return False


def response_text(obj):
  fb = obj.get('promptFeedback') or {}
  if fb.get('blockReason'):
    raise RequestFailed('Yêu cầu bị chặn: %s' % fb.get('blockReason'))
  cands = obj.get('candidates') or []
  if not cands:
    raise InvalidOutput('Model không trả về candidate nào')
  c = cands[0] or {}
  parts = (c.get('content') or {}).get('parts') or []
  text = ''.join(p.get('text', '') for p in parts if isinstance(p, dict) and not p.get('thought'))
  if not text.strip():
    raise InvalidOutput('Model không trả về nội dung (finishReason=%s)' % c.get('finishReason'))
  return text


# ---------------------------------------------------------------- part builders
def video_part(file_uri, start_s=None, end_s=None, mime_type=None):
  fd = {'file_uri': file_uri}
  if mime_type:
    fd['mime_type'] = mime_type
  part = {'file_data': fd}
  meta = {}
  if start_s is not None:
    meta['start_offset'] = '%ds' % int(start_s)
  if end_s is not None:
    meta['end_offset'] = '%ds' % int(end_s)
  if meta:
    part['video_metadata'] = meta
  return part


def text_part(text):
  return {'text': text}
