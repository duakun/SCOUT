"""Tiny stdlib HTTP helper shared by all SCOUT source adapters.

A single cookie-aware opener is shared across calls so that a warm-up GET
(e.g. https://www.bilibili.com/ to obtain ``buvid3``) sets cookies that are
re-sent on later API calls to the same site.
"""
import gzip
import http.cookiejar
import json
import urllib.parse
import urllib.request
import zlib

USER_AGENT = ('Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 '
              '(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36')
MAX_BYTES = 5_000_000

COOKIES = http.cookiejar.CookieJar()
_OPENER = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(COOKIES))
_WARMED = set()


def _safe_url(url):
  """URL without query string, for error messages (never leak params/tokens)."""
  p = urllib.parse.urlsplit(url)
  return p.scheme + '://' + p.netloc + p.path


def _decode_body(raw, encoding):
  encoding = (encoding or '').lower()
  if encoding == 'gzip' or raw[:2] == b'\x1f\x8b':
    return gzip.decompress(raw)
  if encoding == 'deflate':
    try:
      return zlib.decompress(raw)
    except zlib.error:
      return zlib.decompress(raw, -zlib.MAX_WBITS)
  return raw


def get_bytes(url, *, headers=None, timeout=15, accept='application/json, text/plain, */*'):
  h = {'User-Agent': USER_AGENT, 'Accept': accept,
       'Accept-Language': 'zh-CN,zh;q=0.9,ko;q=0.8,en;q=0.7', 'Accept-Encoding': 'gzip'}
  h.update(headers or {})
  request = urllib.request.Request(url, headers=h)
  with _OPENER.open(request, timeout=timeout) as r:
    if r.status != 200:
      raise ValueError('HTTP %s from %s' % (r.status, _safe_url(url)))
    return _decode_body(r.read(MAX_BYTES), r.headers.get('Content-Encoding'))


def warm_up(url, *, timeout=15, force=False):
  """GET a page once per process so the shared jar receives its cookies."""
  if url in _WARMED and not force:
    return
  get_bytes(url, timeout=timeout, accept='text/html,application/xhtml+xml,*/*;q=0.8')
  _WARMED.add(url)


def has_cookie(name, domain_suffix=''):
  return any(c.name == name and c.domain.endswith(domain_suffix) for c in COOKIES)


def set_cookie(name, value, domain, path='/'):
  """Inject a cookie into the shared jar (e.g. a device id returned in a JSON body)."""
  COOKIES.set_cookie(http.cookiejar.Cookie(
    0, name, str(value), None, False, domain, True, domain.startswith('.'), path, True,
    True, None, False, None, None, {}))


def get_json(url, *, headers=None, cookies_from=None, timeout=15):
  """Fetch ``url`` and decode JSON. Raises on non-200 or invalid JSON.

  ``cookies_from``: optional page URL fetched first (once per process) so its
  Set-Cookie headers land in the shared cookie jar.
  """
  if cookies_from:
    warm_up(cookies_from, timeout=timeout)
  body = get_bytes(url, headers=headers, timeout=timeout)
  try:
    return json.loads(body.decode('utf-8'))
  except (UnicodeDecodeError, json.JSONDecodeError) as e:
    raise ValueError('Bad JSON from %s: %s' % (_safe_url(url), e.__class__.__name__)) from None
