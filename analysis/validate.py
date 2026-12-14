"""Validation of the model's observation record (reject hallucinated timestamps / bad enums)."""
from . import schema as sc

TOLERANCE_S = 2.0


def _is_num(x):
  return isinstance(x, (int, float)) and not isinstance(x, bool)


def _in_windows(t, windows, tol):
  for s, e in windows:
    lo = s - tol
    hi = (e + tol) if e is not None else float('inf')
    if lo <= t <= hi:
      return True
  return False


def _same_window(s, e, windows, tol):
  for ws, we in windows:
    hi = (we + tol) if we is not None else float('inf')
    if ws - tol <= s and e <= hi:
      return True
  return False


def _fmt_windows(windows):
  return ', '.join('%s–%s s' % (s, '?' if e is None else e) for s, e in windows)


class _V:
  def __init__(self, windows, tol):
    self.windows = windows
    self.tol = tol
    self.errors = []

  def err(self, path, msg):
    self.errors.append('%s: %s' % (path, msg))

  def req(self, obj, key, path):
    if not isinstance(obj, dict) or key not in obj:
      self.err(path + '.' + key, 'thiếu trường bắt buộc')
      return False
    return True

  def enum(self, obj, key, allowed, path, nullable=False):
    if not self.req(obj, key, path):
      return
    v = obj[key]
    if v is None and nullable:
      return
    if v not in allowed:
      self.err(path + '.' + key, 'giá trị %r không hợp lệ' % (v,))

  def text(self, obj, key, path, nullable=False):
    if not self.req(obj, key, path):
      return
    v = obj[key]
    if v is None and nullable:
      return
    if not isinstance(v, str):
      self.err(path + '.' + key, 'phải là chuỗi')

  def span(self, obj, path, required=True):
    s, e = obj.get('start_s'), obj.get('end_s')
    if s is None and e is None and not required:
      return
    if not _is_num(s) or not _is_num(e):
      self.err(path, 'start_s/end_s phải là số')
      return
    if s < 0 or e < s:
      self.err(path, 'end_s (%s) < start_s (%s) hoặc âm' % (e, s))
      return
    for t in (s, e):
      if not _in_windows(t, self.windows, self.tol):
        self.err(path, 'mốc %s s nằm ngoài các đoạn được xem (%s)' % (t, _fmt_windows(self.windows)))
        return
    if not _same_window(s, e, self.windows, self.tol):
      self.err(path, 'khoảng %s–%s s vắt qua phần video không được xem (%s)' % (s, e, _fmt_windows(self.windows)))

  def claim(self, obj, path):
    if not isinstance(obj, dict):
      self.err(path, 'phải là object')
      return
    self.enum(obj, 'status', sc.STATUSES, path)
    self.text(obj, 'note', path)
    self.span(obj, path, required=obj.get('status') == 'observed')


def validate(record, windows, tolerance=TOLERANCE_S):
  """Return a list of error strings (empty list = valid). ``windows``: [[start_s, end_s|None], …]."""
  v = _V([list(w) for w in windows], tolerance)
  if not isinstance(record, dict):
    return ['record: phải là object JSON']
  v.enum(record, 'footage_type', sc.FOOTAGE_TYPES, 'record')
  v.enum(record, 'gameplay_presence', sc.GAMEPLAY_PRESENCE, 'record')
  if v.req(record, 'gameplay_seconds', 'record') and (not _is_num(record['gameplay_seconds']) or record['gameplay_seconds'] < 0):
    v.err('record.gameplay_seconds', 'phải là số ≥ 0')
  if v.req(record, 'promotional_suspected', 'record') and not isinstance(record['promotional_suspected'], bool):
    v.err('record.promotional_suspected', 'phải là boolean')
  v.text(record, 'game_hint', 'record', nullable=True)
  if v.req(record, 'evidence', 'record'):
    if not isinstance(record['evidence'], list):
      v.err('record.evidence', 'phải là mảng')
    else:
      for i, ev in enumerate(record['evidence']):
        p = 'evidence[%d]' % i
        if not isinstance(ev, dict):
          v.err(p, 'phải là object')
          continue
        v.enum(ev, 'dimension', sc.DIMENSIONS, p)
        v.enum(ev, 'status', sc.STATUSES, p)
        v.text(ev, 'observation', p)
        v.span(ev, p, required=ev.get('status') in ('observed', 'inferred'))
  sig = record.get('signals')
  if not isinstance(sig, dict):
    v.err('record.signals', 'thiếu hoặc không phải object')
  else:
    mech = sig.get('mechanics')
    if not isinstance(mech, list):
      v.err('signals.mechanics', 'phải là mảng')
    else:
      for i, m in enumerate(mech):
        p = 'signals.mechanics[%d]' % i
        if not isinstance(m, dict):
          v.err(p, 'phải là object')
          continue
        v.text(m, 'name', p)
        v.span(m, p)
    for k in ('mechanics_interact', 'repetitive_loop', 'progression_changes_gameplay', 'level_goal_strategy', 'decision_depth'):
      if v.req(sig, k, 'signals'):
        v.claim(sig[k], 'signals.' + k)
    meta = sig.get('meta_systems')
    if not isinstance(meta, list):
      v.err('signals.meta_systems', 'phải là mảng')
    else:
      for i, m in enumerate(meta):
        p = 'signals.meta_systems[%d]' % i
        if not isinstance(m, dict):
          v.err(p, 'phải là object')
          continue
        v.enum(m, 'system', sc.META_KINDS, p)
        v.enum(m, 'interaction', sc.META_INTERACTION, p)
        v.enum(m, 'affects_core_gameplay', sc.STATUSES, p)
        v.span(m, p)
    v.enum(sig, 'complexity', sc.COMPLEXITY, 'signals')
    ui = sig.get('ui_only_elements')
    if not isinstance(ui, list) or not all(isinstance(x, str) for x in ui):
      v.err('signals.ui_only_elements', 'phải là mảng chuỗi')
  if v.req(record, 'timeline', 'record'):
    if not isinstance(record['timeline'], list):
      v.err('record.timeline', 'phải là mảng')
    else:
      for i, row in enumerate(record['timeline']):
        p = 'timeline[%d]' % i
        if not isinstance(row, dict):
          v.err(p, 'phải là object')
          continue
        for k in ('seen_heard', 'technique', 'viewer_effect_hypothesis'):
          v.text(row, k, p)
        v.span(row, p)
  la = record.get('lane_a')
  if not isinstance(la, dict):
    v.err('record.lane_a', 'thiếu hoặc không phải object')
  else:
    hook = la.get('hook')
    if not isinstance(hook, dict):
      v.err('lane_a.hook', 'thiếu hoặc không phải object')
    else:
      if not isinstance(hook.get('present'), bool):
        v.err('lane_a.hook.present', 'phải là boolean')
      v.text(hook, 'text', 'lane_a.hook')
      ts = hook.get('timestamp_s')
      if hook.get('present') is True:
        if not _is_num(ts) or not _in_windows(ts, v.windows, v.tol):
          v.err('lane_a.hook.timestamp_s', 'hook có mặt nhưng mốc thời gian thiếu hoặc nằm ngoài đoạn được xem')
      elif ts is not None and (not _is_num(ts) or not _in_windows(ts, v.windows, v.tol)):
        v.err('lane_a.hook.timestamp_s', 'mốc thời gian không hợp lệ')
    for k in ('keeps_watching', 'improvements', 'takeaway'):
      v.text(la, k, 'lane_a')
    if la.get('metrics') != sc.METRICS_TEXT:
      v.err('lane_a.metrics', 'phải đúng "%s"' % sc.METRICS_TEXT)
  return v.errors


def strict_note(errors, windows):
  """Extra instruction appended to the retry request."""
  shown = '\n'.join('- ' + e for e in errors[:15])
  return ('LẦN TRƯỚC BẢN GHI BỊ TỪ CHỐI vì các lỗi sau:\n%s\n'
          'Hãy trả lại bản ghi đầy đủ, đúng schema. Mọi mốc start_s/end_s phải là giây của video GỐC và nằm trong: %s '
          '(dung sai 2 s), end_s ≥ start_s, và start_s/end_s của một mục phải cùng nằm trong MỘT đoạn. Không thấy thì dùng status "unknown" và start_s/end_s = null cho claim. '
          'lane_a.metrics phải là "Not provided".' % (shown, _fmt_windows(windows)))
