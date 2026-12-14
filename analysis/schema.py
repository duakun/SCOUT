"""Constrained JSON schema of the per-video "observation record" (prompt scout-v3).

One multimodal call returns BOTH lanes:
- Lane B facts: footage type, gameplay presence, five-dimension evidence, structured signals
  that analysis/rules.py turns into a game type (the model never picks the class itself);
- Lane A: Timeline Evidence + Template 02 sections.
All timestamps are seconds of the ORIGINAL video. Free text is Vietnamese.
The schema uses the OpenAPI subset accepted by Gemini ``responseSchema``.
"""

FOOTAGE_TYPES = ['gameplay', 'ad_creative', 'trailer', 'reaction', 'livestream', 'non_game']
GAMEPLAY_PRESENCE = ['observed', 'absent', 'unclear']
DIMENSIONS = ['core_mechanic', 'gameplay_loop', 'progression', 'meta_systems', 'complexity']
STATUSES = ['observed', 'inferred', 'unknown', 'absent_in_this_video']
COMPLEXITY = ['low', 'medium', 'high', 'unknown']
META_KINDS = ['shop', 'equipment', 'build', 'skill_tree', 'inventory', 'resource_loop', 'collection', 'idle',
              'management', 'other']
META_INTERACTION = ['interacted', 'ui_only']
GAME_TYPES = ['Hyper-casual', 'Hybrid-casual', 'Casual', 'Uncertain']
CONFIDENCE = ['high', 'medium', 'low']
METRICS_TEXT = 'Not provided'

S, N, I, B, A, O = 'STRING', 'NUMBER', 'INTEGER', 'BOOLEAN', 'ARRAY', 'OBJECT'


def _str(desc=None, enum=None, nullable=False):
  d = {'type': S}
  if enum:
    d['enum'] = list(enum)
  if desc:
    d['description'] = desc
  if nullable:
    d['nullable'] = True
  return d


def _num(desc=None, nullable=False):
  d = {'type': N}
  if desc:
    d['description'] = desc
  if nullable:
    d['nullable'] = True
  return d


def _obj(props, required=None, desc=None):
  d = {'type': O, 'properties': props, 'propertyOrdering': list(props), 'required': list(required or props)}
  if desc:
    d['description'] = desc
  return d


def _arr(item, desc=None, max_items=None):
  d = {'type': A, 'items': item}
  if desc:
    d['description'] = desc
  if max_items:
    d['maxItems'] = max_items
  return d


T_START = 'Giây bắt đầu, tính theo video GỐC'
T_END = 'Giây kết thúc, tính theo video GỐC, >= start_s'

CLAIM = _obj({
  'status': _str('observed chỉ khi thấy trực tiếp trên hình', STATUSES),
  'start_s': _num(T_START, nullable=True),
  'end_s': _num(T_END, nullable=True),
  'note': _str('Mô tả ngắn điều nhìn thấy (tiếng Việt)'),
})

OBSERVATION_SCHEMA = _obj({
  'footage_type': _str('Loại footage chủ đạo', FOOTAGE_TYPES),
  'gameplay_presence': _str('Có gameplay thật trên hình không', GAMEPLAY_PRESENCE),
  'gameplay_seconds': _num('Tổng số giây gameplay thật nhìn thấy (ước lượng, trong các đoạn được xem)'),
  'promotional_suspected': {'type': B, 'description': 'Footage có dấu hiệu quảng cáo/dựng/giả lập gameplay'},
  'game_hint': _str('Tên game nhìn thấy trên màn hình, hoặc null', nullable=True),
  'evidence': _arr(_obj({
    'start_s': _num(T_START + '; null nếu status là unknown/absent_in_this_video', nullable=True),
    'end_s': _num(T_END + '; null nếu status là unknown/absent_in_this_video', nullable=True),
    'dimension': _str(None, DIMENSIONS), 'status': _str(None, STATUSES),
    'observation': _str('Quan sát cụ thể, tiếng Việt'),
  }), 'Bằng chứng theo 5 chiều gameplay, theo thứ tự thời gian', 40),
  'signals': _obj({
    'mechanics': _arr(_obj({'name': _str('Cơ chế cốt lõi: thao tác người chơi -> kết quả'),
                            'start_s': _num(T_START), 'end_s': _num(T_END)}),
                      'Các cơ chế cốt lõi KHÁC NHAU thực sự thấy người chơi thao tác', 10),
    'mechanics_interact': CLAIM,
    'repetitive_loop': CLAIM,
    'progression_changes_gameplay': CLAIM,
    'meta_systems': _arr(_obj({
      'system': _str(None, META_KINDS),
      'interaction': _str('interacted = thấy người chơi dùng; ui_only = chỉ thấy nhãn/nút', META_INTERACTION),
      'affects_core_gameplay': _str('Có thấy hệ thống này làm thay đổi gameplay cốt lõi về sau không', STATUSES),
      'start_s': _num(T_START), 'end_s': _num(T_END),
      'note': _str('Tiếng Việt'),
    }), 'Hệ thống meta nhìn thấy', 10),
    'level_goal_strategy': CLAIM,
    'decision_depth': CLAIM,
    'complexity': _str('Độ phức tạp nhìn thấy (không dựa vào đồ hoạ)', COMPLEXITY),
    'ui_only_elements': _arr(_str(), 'Yếu tố chỉ là nhãn UI: số level, bộ đếm tiền, skin, nút nâng cấp chưa thấy tác dụng', 10),
  }),
  'timeline': _arr(_obj({
    'start_s': _num(T_START), 'end_s': _num(T_END),
    'seen_heard': _str('Điều thấy/nghe được'), 'technique': _str('Kỹ thuật sáng tạo'),
    'viewer_effect_hypothesis': _str('Giả thuyết tác động tới người xem (không phải số liệu)'),
  }), 'Timeline Evidence theo thứ tự thời gian', 30),
  'lane_a': _obj({
    'hook': _obj({'present': {'type': B}, 'timestamp_s': _num(T_START, nullable=True),
                  'text': _str('Mô tả hook; ghi "Absent" nếu không có hook')}),
    'keeps_watching': _str('What Keeps Viewers Watching'),
    'improvements': _str('Areas for Improvement'),
    'takeaway': _str('Overall Takeaway'),
    'metrics': _str('Luôn là "Not provided"', [METRICS_TEXT]),
  }),
  'limitations': _str('Giới hạn quan sát: không có âm thanh, chất lượng thấp, chỉ xem một phần...'),
})

CROSS_TITLES_01 = ['1. Content Overview', '2. Platform & Content Position', '3. Content Structure',
                   '4. Value Proposition / Appeal', '5. Visual & Editing Analysis', '6. Audience Motivation',
                   '7. Social Format & Distribution Cues', '8. Creative Pattern', '9. Viewer Engagement Hypotheses',
                   '10. Creative Opportunities', '11. Iteration Strategy', '12. Final Research Summary']
CROSS_TITLES_03 = ['1. Hook', '2. What Works Well', '3. Why Does It Work', '4. Points Needing Improvement',
                   '5. Final Pattern Summary']

CROSS_SCHEMA = _obj({
  'context_01': {'type': A, 'items': _str(), 'minItems': 12, 'maxItems': 12,
                 'description': 'Đúng 12 đoạn, theo thứ tự 12 mục Template 01'},
  'template_03': {'type': A, 'items': _str(), 'minItems': 5, 'maxItems': 5,
                  'description': 'Đúng 5 đoạn, theo thứ tự 5 mục Template 03'},
})
