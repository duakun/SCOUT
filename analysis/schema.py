"""Constrained JSON schema of the per-video "observation record" (prompt scout-v4).

One multimodal call returns observed facts only: footage type, whether a person/creator is on
screen, whether the game is a mobile casual game, gameplay presence, five-dimension evidence and
structured signals. analysis/rules.py turns them into a video kind (for the #rank filter) and a
game type; the model never picks either label itself.
All timestamps are seconds of the ORIGINAL video. Free text is Vietnamese.
The schema uses the OpenAPI subset accepted by Gemini ``responseSchema``.
"""

FOOTAGE_TYPES = ['gameplay', 'ad_creative', 'trailer', 'reaction', 'livestream', 'non_game']
GAMEPLAY_PRESENCE = ['observed', 'absent', 'unclear']
CREATOR_PRESENCE = ['on_camera', 'voice_only', 'none', 'unclear']
GAME_SCOPES = ['mobile_casual', 'core', 'no_game', 'unclear']
VIDEO_KINDS = ['creator', 'gameplay', 'ad', 'other']
DIMENSIONS = ['core_mechanic', 'gameplay_loop', 'progression', 'meta_systems', 'complexity']
STATUSES = ['observed', 'inferred', 'unknown', 'absent_in_this_video']
COMPLEXITY = ['low', 'medium', 'high', 'unknown']
META_KINDS = ['shop', 'equipment', 'build', 'skill_tree', 'inventory', 'resource_loop', 'collection', 'idle',
              'management', 'other']
META_INTERACTION = ['interacted', 'ui_only']
GAME_TYPES = ['Hyper-casual', 'Hybrid-casual', 'Casual', 'Uncertain']
CONFIDENCE = ['high', 'medium', 'low']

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
  'creator_presence': _str('Có người thật (creator/influencer) xuất hiện không: on_camera = thấy mặt/người trong khung hình '
                           '(kể cả facecam); voice_only = chỉ nghe giọng người bình luận; none; unclear', CREATOR_PRESENCE),
  'game_scope': _str('Game trong video: mobile_casual = game mobile casual/hyper/hybrid/puzzle; core = game core/midcore '
                     'hoặc PC/console (bắn súng, MOBA, RPG nặng, Minecraft, Roblox, GTA...); no_game; unclear', GAME_SCOPES),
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
  'limitations': _str('Giới hạn quan sát: không có âm thanh, chất lượng thấp, chỉ xem một phần...'),
})
