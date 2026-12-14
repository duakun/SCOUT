"""Deterministic classifier over a validated observation record (classifier 2.0).

Two labels per video:
- video kind (VK rules, see KIND_RULES): what the #rank page keeps by default. Short videos of a
  casual mobile game that show a creator ('creator'), the game itself ('gameplay') or an ad ('ad');
  anything else is 'other' (not a video game, a core/PC/console game, a trailer, no gameplay).
- game type (R0-R6 below). Only gameplay evidence is used. Hook quality, virality, editing, engagement, views and any
metric are never read. Absence of visible meta is never treated as proof of "no meta".

Rule order (first match wins, see RULES for the table):
  R0  footage is reaction / trailer / non_game, or an ad without real gameplay  -> Uncertain
  R1  gameplay not observed, under MIN_GAMEPLAY_S, or no observed core mechanic   -> Uncertain
  R2  genuine contradiction: a progression/meta signal says absent_in_this_video
      while an evidence row says observed, or vice versa                           -> Uncertain (+alt_class)
  R3  progression or meta OBSERVED to change subsequent core gameplay              -> Hybrid-casual
  R4  interacting mechanics / observed decision depth (board state carries over
      many moves) / high complexity                                                -> Casual
      (level design or a per-level goal alone is NOT Casual: one-shot level puzzles
      and timed collection levels are the hyper-casual format; it only sets alt Casual)
      (a progression/meta row with no observed gameplay change, e.g. a decoration
      shop, is allowed here and only sets alt_class Hybrid-casual)
  R5  one simple mechanic (or several that never interact) + observed loop + low complexity
      + no observed persistent progression and NO observed/inferred progression
      or meta evidence row                                                         -> Hyper-casual (never "no meta")
  AD  footage_type=ad_creative with gameplay: classified as above, then reported as
      Uncertain with that class as alt_class (ad footage often differs from the real game)
  R6  anything else                                                                -> Uncertain (+alt_class)
"""
from . import CLASSIFIER_VERSION  # noqa: F401  (re-exported: rules.CLASSIFIER_VERSION)

MIN_GAMEPLAY_S = 8
NON_GAMEPLAY = {'reaction', 'trailer', 'non_game'}

RULES = [
  ('R0', 'Footage reaction / trailer / không phải game, hoặc quảng cáo không có gameplay thật', 'Uncertain'),
  ('R1', 'Không thấy gameplay thật, gameplay dưới %d s, hoặc không thấy cơ chế cốt lõi' % MIN_GAMEPLAY_S, 'Uncertain'),
  ('R2', 'Mâu thuẫn thật: tín hiệu ghi absent_in_this_video nhưng bằng chứng ghi observed (hoặc ngược lại)', 'Uncertain + alt_class'),
  ('R3', 'Thấy nâng cấp/tiến trình/meta làm thay đổi gameplay cốt lõi về sau', 'Hybrid-casual'),
  ('R4', 'Nhiều cơ chế tương tác, hoặc thấy quyết định ảnh hưởng nhiều nước sau (bàn chơi tích luỹ), hoặc độ phức tạp cao '
         '(shop/meta không làm đổi gameplay chỉ đặt alt_class Hybrid-casual)', 'Casual'),
  ('R5', 'Một cơ chế đơn giản + vòng lặp ngắn lặp lại + độ phức tạp thấp + chưa thấy tiến trình bền vững '
         '+ không có bằng chứng tiến trình/meta observed hay inferred', 'Hyper-casual'),
  ('R6', 'Không đủ bằng chứng để phân biệt', 'Uncertain + alt_class'),
  ('AD', 'Footage quảng cáo có gameplay: phân loại như trên rồi hạ về Uncertain, giữ kết quả ở alt_class', 'Uncertain + alt_class'),
]

DIM_VI = {'core_mechanic': 'cơ chế cốt lõi', 'gameplay_loop': 'vòng lặp gameplay', 'progression': 'tiến trình',
          'meta_systems': 'hệ thống meta', 'complexity': 'độ phức tạp'}
MISSING_VI = {
  'core_mechanic': 'Chưa thấy rõ thao tác người chơi và kết quả (cơ chế cốt lõi)',
  'gameplay_loop': 'Chưa thấy một vòng lặp gameplay hoàn chỉnh',
  'progression': 'Chưa thấy nâng cấp/tiến trình làm thay đổi gameplay về sau',
  'meta_systems': 'Chưa thấy người chơi tương tác với hệ thống meta (shop, trang bị, kỹ năng...)',
  'complexity': 'Chưa đủ cảnh để đánh giá độ phức tạp',
}
RANK = {'low': 0, 'medium': 1, 'high': 2}
COMPLEXITY_VI = {'low': 'thấp', 'medium': 'trung bình', 'high': 'cao', 'unknown': 'chưa rõ'}


def ts(sec):
  try:
    s = int(round(float(sec)))
  except (TypeError, ValueError):
    return '?'
  return '%d:%02d:%02d' % (s // 3600, s % 3600 // 60, s % 60) if s >= 3600 else '%d:%02d' % (s // 60, s % 60)


def span(obj):
  s, e = (obj or {}).get('start_s'), (obj or {}).get('end_s')
  if s is None:
    return ''
  return ts(s) if e is None or int(round(e)) == int(round(s)) else '%s–%s' % (ts(s), ts(e))


def _status(claim):
  return (claim or {}).get('status') or 'unknown'


def _cap(conf, cap):
  return conf if RANK[conf] <= RANK[cap] else cap


def _dims(record, status='observed'):
  return {e.get('dimension') for e in record.get('evidence') or [] if e.get('status') == status}


def _first_ev(record, dim, status='observed'):
  for e in sorted(record.get('evidence') or [], key=lambda x: x.get('start_s') or 0):
    if e.get('dimension') == dim and e.get('status') == status:
      return e
  return None


def observed_dimensions(record):
  """Dimensions with direct evidence: observed evidence rows plus observed structured signals."""
  dims = _dims(record)
  sig = record.get('signals') or {}
  if sig.get('mechanics'):
    dims.add('core_mechanic')
  if _status(sig.get('repetitive_loop')) == 'observed':
    dims.add('gameplay_loop')
  if _status(sig.get('progression_changes_gameplay')) == 'observed':
    dims.add('progression')
  if any(isinstance(m, dict) and m.get('interaction') == 'interacted' for m in sig.get('meta_systems') or []):
    dims.add('meta_systems')
  if _status(sig.get('mechanics_interact')) == 'observed' or _status(sig.get('level_goal_strategy')) == 'observed':
    dims.add('complexity')
  return dims


def sufficiency(record, limited_footage=False):
  """Evidence-sufficiency confidence (no probabilities)."""
  dims = observed_dimensions(record)
  secs = record.get('gameplay_seconds') or 0
  ft = record.get('footage_type')
  if len(dims) >= 4 and secs >= 30 and ft in ('gameplay', 'livestream') and not limited_footage:
    conf = 'high'
  elif len(dims) >= 3 and secs >= 15:
    conf = 'medium'
  else:
    conf = 'low'
  if limited_footage:
    conf = _cap(conf, 'medium')
  if ft == 'ad_creative' or record.get('promotional_suspected'):
    conf = 'low'
  return conf


KIND_RULES = [
  ('VK1', 'footage_type=non_game hoặc game_scope=no_game', 'other'),
  ('VK2', 'game_scope=core (game core/midcore, PC/console)', 'other'),
  ('VK3', 'footage_type=trailer', 'other'),
  ('VK4', 'footage_type=ad_creative', 'ad'),
  ('VK5', 'creator_presence=on_camera hoặc footage_type=reaction', 'creator'),
  ('VK6', 'gameplay_presence observed/unclear', 'gameplay'),
  ('VK7', 'Không thấy gameplay', 'other'),
]
KIND_REASON_VI = {
  'VK1': 'Không phải trò chơi điện tử', 'VK2': 'Game core/midcore hoặc PC/console, không phải game casual',
  'VK3': 'Trailer cinematic', 'VK4': 'Video quảng cáo game', 'VK5': 'Có creator/người thật trong video',
  'VK6': 'Video gameplay', 'VK7': 'Không thấy gameplay',
}


def video_kind(record):
  """(kind, rule id) for the #rank filter. Long videos are excluded earlier by duration, without a model call."""
  ft, scope = record.get('footage_type'), record.get('game_scope')
  if ft == 'non_game' or scope == 'no_game':
    rule = 'VK1'
  elif scope == 'core':
    rule = 'VK2'
  elif ft == 'trailer':
    rule = 'VK3'
  elif ft == 'ad_creative':
    rule = 'VK4'
  elif record.get('creator_presence') == 'on_camera' or ft == 'reaction':
    rule = 'VK5'
  elif record.get('gameplay_presence') in ('observed', 'unclear'):
    rule = 'VK6'
  else:
    rule = 'VK7'
  return dict((r, k) for r, _, k in KIND_RULES)[rule], rule


def classify(record, limited_footage=False):
  c = _classify_with_ad(record, limited_footage)
  kind, rule = video_kind(record)
  c.update(video_kind=kind, kind_rule=rule, kind_reason=KIND_REASON_VI[rule])
  return c


def _classify_with_ad(record, limited_footage=False):
  c = _classify(record, limited_footage)
  if record.get('footage_type') == 'ad_creative' and c['game_type'] != 'Uncertain':
    seen = c['game_type']
    c['rule_trace'].append('AD: footage_type=ad_creative -> Uncertain, alt=%s' % seen)
    c['rationale'] = ('Footage là quảng cáo; gameplay trong quảng cáo thường khác game thật. Nếu chỉ dựa vào footage: %s. %s'
                      % (seen, c['rationale']))
    c.update(game_type='Uncertain', confidence='low', alt_class=seen)
  return c


def _classify(record, limited_footage=False):
  sig = record.get('signals') or {}
  ft = record.get('footage_type')
  presence = record.get('gameplay_presence')
  secs = record.get('gameplay_seconds') or 0
  promo = bool(record.get('promotional_suspected'))
  mechanics = [m for m in sig.get('mechanics') or [] if isinstance(m, dict)]
  meta = [m for m in sig.get('meta_systems') or [] if isinstance(m, dict)]
  prog = sig.get('progression_changes_gameplay') or {}
  loop = sig.get('repetitive_loop') or {}
  inter = sig.get('mechanics_interact') or {}
  lgs = sig.get('level_goal_strategy') or {}
  depth = sig.get('decision_depth') or {}
  complexity = sig.get('complexity') or 'unknown'
  observed_dims = observed_dimensions(record)
  ev_dims = _dims(record)
  absent_dims = _dims(record, 'absent_in_this_video')
  trace, missing = [], [MISSING_VI[d] for d in MISSING_VI if d not in observed_dims]
  conf = sufficiency(record, limited_footage)
  core_ev = _first_ev(record, 'core_mechanic')
  meta_hit = [m for m in meta if m.get('interaction') == 'interacted' and m.get('affects_core_gameplay') == 'observed']
  meta_inferred = [m for m in meta if m.get('affects_core_gameplay') == 'inferred' or m.get('interaction') == 'ui_only']
  hybrid_obs = _status(prog) == 'observed' or bool(meta_hit)
  pm_all = [e for e in record.get('evidence') or [] if isinstance(e, dict) and e.get('dimension') in ('progression', 'meta_systems')
            and e.get('status') in ('observed', 'inferred')]
  # A progression row while the model explicitly judged that nothing changes later gameplay
  # (progression_changes_gameplay = absent_in_this_video) is level flow / UI: a level-complete screen,
  # a map progress bar, "Level UP" with no visible effect. It hints Hybrid but does not block R5.
  prog_ui_rows = [e for e in pm_all if e.get('dimension') == 'progression' and _status(prog) == 'absent_in_this_video']
  pm_rows = [e for e in pm_all if e not in prog_ui_rows]
  hybrid_hint = _status(prog) == 'inferred' or bool(meta_inferred) or bool(pm_rows)
  casual_reasons = []
  if len(mechanics) >= 2 and _status(inter) == 'observed':
    casual_reasons.append('nhiều cơ chế tương tác nhau (%s)' % span(inter))
  if _status(depth) == 'observed':
    casual_reasons.append('quyết định ảnh hưởng nhiều nước sau, bàn chơi tích luỹ (%s)' % span(depth))
  if complexity == 'high':
    casual_reasons.append('độ phức tạp quan sát được cao')

  def out(gt, confidence, alt, rationale, rule):
    trace.append(rule)
    if promo:
      missing.append('Footage có dấu hiệu quảng cáo/dựng sẵn, có thể không phản ánh gameplay thật')
    if limited_footage:
      missing.append('Chỉ xem một phần video hoặc footage dưới 15 s')
    return {'game_type': gt, 'confidence': confidence, 'alt_class': alt, 'rationale': rationale,
            'missing_evidence': list(dict.fromkeys(missing)), 'rule_trace': trace}

  # R0: non-gameplay footage
  if ft in NON_GAMEPLAY or (ft == 'ad_creative' and presence != 'observed'):
    label = {'reaction': 'video reaction', 'trailer': 'trailer', 'non_game': 'nội dung không phải game',
             'ad_creative': 'quảng cáo không có gameplay thật'}[ft]
    return out('Uncertain', 'low', None,
               'Footage chủ yếu là %s; không dùng để suy ra loại game. Cần video có gameplay thật.' % label,
               'R0: footage_type=%s, gameplay_presence=%s -> Uncertain' % (ft, presence))
  # R1: insufficient gameplay
  if presence != 'observed' or secs < MIN_GAMEPLAY_S or not (mechanics or core_ev):
    why = ('không thấy gameplay thật' if presence != 'observed' else
           'chỉ có khoảng %d s gameplay' % secs if secs < MIN_GAMEPLAY_S else 'không thấy rõ cơ chế cốt lõi')
    return out('Uncertain', 'low', None, 'Không đủ gameplay để phân loại: %s.' % why,
               'R1: gameplay_presence=%s, gameplay_seconds=%s, mechanics=%d -> Uncertain' % (presence, secs, len(mechanics)))
  trace.append('R1: đạt (gameplay %s s, %d cơ chế, chiều quan sát: %s)' % (
    secs, len(mechanics), ', '.join(sorted(observed_dims)) or 'không'))
  mech_txt = '; '.join('%s (%s)' % (m.get('name', '?'), span(m)) for m in mechanics[:3]) or (
    '%s (%s)' % (core_ev.get('observation', ''), span(core_ev)) if core_ev else '')
  # R2: contradictions on the dimensions that separate Hybrid from the rest
  contra = []
  if hybrid_obs and 'progression' in absent_dims and _status(prog) == 'observed':
    contra.append('tiến trình vừa được ghi "observed" vừa "absent_in_this_video"')
  if meta_hit and 'meta_systems' in absent_dims:
    contra.append('meta vừa được ghi có tác động vừa "absent_in_this_video"')
  if contra:
    alt = 'Hybrid-casual' if (hybrid_obs or 'progression' in ev_dims or 'meta_systems' in ev_dims) else ('Casual' if casual_reasons else 'Hyper-casual')
    return out('Uncertain', 'low', alt, 'Bằng chứng mâu thuẫn: %s. Cần xem thêm footage.' % '; '.join(contra),
               'R2: mâu thuẫn (%s) -> Uncertain, alt=%s' % ('; '.join(contra), alt))
  if pm_rows and not hybrid_obs:
    e = sorted(pm_rows, key=lambda x: x.get('start_s') or 0)[0]
    trace.append('Có bằng chứng %s "%s" (%s) nhưng không thấy làm thay đổi gameplay: chặn R5, alt_class=Hybrid-casual' % (
      DIM_VI.get(e.get('dimension'), e.get('dimension')), e.get('status'), span(e) or 'không rõ mốc'))
  # R3: hybrid-casual
  if hybrid_obs:
    if _status(prog) == 'observed':
      what = 'nâng cấp/tiến trình làm thay đổi gameplay về sau (%s: %s)' % (span(prog), prog.get('note', ''))
    else:
      m = meta_hit[0]
      what = 'hệ thống %s được dùng và làm thay đổi gameplay (%s: %s)' % (m.get('system'), span(m), m.get('note', ''))
    alt = 'Casual' if casual_reasons else None
    return out('Hybrid-casual', conf, alt,
               'Cơ chế cốt lõi: %s. Thấy %s.' % (mech_txt, what) + (' Cũng có dấu hiệu Casual: %s.' % '; '.join(casual_reasons) if alt else ''),
               'R3: progression_changes_gameplay=%s, meta tác động quan sát được=%d -> Hybrid-casual' % (_status(prog), len(meta_hit)))
  # R4: casual
  if casual_reasons:
    alt = 'Hybrid-casual' if hybrid_hint else None
    c = conf
    if (_status(depth) == 'observed' and secs >= 20 and not limited_footage
        and ft in ('gameplay', 'livestream') and not promo):
      c = 'high'
    return out('Casual', c, alt,
               'Cơ chế: %s. Video cho thấy %s; chưa thấy meta làm thay đổi gameplay.' % (mech_txt, '; '.join(casual_reasons)),
               'R4: %s -> Casual' % '; '.join(casual_reasons))
  # R5: hyper-casual (never concludes "no meta")
  single = len(mechanics) <= 1 or _status(inter) != 'observed'
  loop_seen = _status(loop) == 'observed' or 'gameplay_loop' in ev_dims
  persistent = (_status(prog) in ('observed', 'inferred') or any(m.get('interaction') == 'interacted' for m in meta)
                or bool(pm_rows))
  if single and loop_seen and complexity == 'low' and not persistent:
    c = _cap(conf, 'medium')
    if secs < 20:
      c = 'low'
    alt = 'Hybrid-casual' if hybrid_hint or prog_ui_rows or _status(prog) == 'unknown' else None
    if not alt and _status(lgs) == 'observed':
      alt = 'Casual'
      trace.append('Có thiết kế màn/mục tiêu (%s) nhưng mỗi màn là lời giải ngắn, không thấy độ sâu quyết định: alt_class=Casual' % span(lgs))
    if prog_ui_rows:
      trace.append('Tiến trình chỉ ở mức UI/qua màn (%s), không thấy làm đổi gameplay: không chặn R5, alt_class=Hybrid-casual'
                   % span(prog_ui_rows[0]))
    return out('Hyper-casual', c, alt,
               'Một cơ chế đơn giản: %s; vòng lặp ngắn lặp lại (%s); độ phức tạp thấp. '
               'Video chưa cho thấy tiến trình bền vững, điều này không có nghĩa game không có meta.' % (mech_txt, span(loop)),
               'R5: 1 cơ chế, repetitive_loop=observed, complexity=low, chưa thấy tiến trình -> Hyper-casual')
  # R6: insufficient to separate classes
  if hybrid_hint:
    alt = 'Hybrid-casual'
  elif single and complexity in ('low', 'unknown'):
    alt = 'Hyper-casual'
  else:
    alt = 'Casual' if len(mechanics) >= 2 else None
  gaps = []
  if not loop_seen:
    gaps.append('chưa thấy vòng lặp lặp lại')
  if complexity not in ('low',):
    gaps.append('độ phức tạp %s' % COMPLEXITY_VI.get(complexity, complexity))
  if not single:
    gaps.append('%d cơ chế nhưng chưa thấy chúng tương tác' % len(mechanics))
  if persistent and _status(prog) != 'observed':
    gaps.append('có dấu hiệu tiến trình/meta nhưng chưa thấy tác động lên gameplay')
  return out('Uncertain', 'low', alt,
             'Cơ chế: %s. Chưa đủ bằng chứng để phân biệt loại game (%s).' % (mech_txt, '; '.join(gaps) or 'thiếu bằng chứng'),
             'R6: %s -> Uncertain, alt=%s' % ('; '.join(gaps) or 'thiếu bằng chứng', alt))
