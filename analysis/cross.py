"""Cross-video report (Template 01 context + Template 03) from STORED per-video reports.

Text-only call: the model never re-watches videos here, it compares the individual reports
that were produced from actual footage. Only run when ≥2 originals (no duplicates) exist.
"""
import json

from . import schema as sc

CROSS_SYSTEM = """Bạn là chuyên gia Social Video Analysis v3.0. Bạn nhận các báo cáo Template 02 đã được viết riêng cho từng video
(mỗi báo cáo dựa trên footage thật, có mốc thời gian). Hãy viết:
1) context_01: đúng 12 đoạn theo thứ tự 12 mục Template 01: %s.
2) template_03: đúng 5 đoạn theo thứ tự 5 mục Template 03: %s.
Quy tắc:
- Chỉ dùng thông tin có trong các báo cáo; trích dẫn video_id và mốc thời gian (m:ss) khi nêu bằng chứng.
- So sánh các đặc điểm đã được xác minh; không bịa thứ hạng hiệu quả, không suy ra số liệu.
- Thiếu bằng chứng ghi "Unknown"; yếu tố không có ghi "Absent"; số liệu ghi "Not provided".
- Phân biệt giả thuyết với kết quả đã kiểm chứng; tác động tới người xem chỉ là giả thuyết.
- Không gộp các loại nội dung khác nhau thành một.
- Mục 12 của Template 01 và mục 5 của Template 03 nêu 3 insight và 3 thử nghiệm có thể kiểm chứng (mỗi thử nghiệm đổi một biến).
- Viết tiếng Việt, văn bản thuần: đoạn cách nhau bằng \\n, gạch đầu dòng bắt đầu bằng "- ". Không Markdown/HTML.""" % (
  '; '.join(sc.CROSS_TITLES_01), '; '.join(sc.CROSS_TITLES_03))


def compact_report(r):
  return {k: r.get(k) for k in ('video_id', 'platform', 'title', 'duration_seconds', 'analyzed_windows', 'footage_type',
                                'game_hint', 'timeline', 'lane_a')}


def build_parts(reports, ids):
  payload = [compact_report(reports[i]) for i in ids if i in reports]
  return [{'text': 'Phạm vi so sánh: %d video. Thứ hạng/số liệu: Not provided.\nBÁO CÁO TỪNG VIDEO (JSON):\n%s' % (
    len(payload), json.dumps(payload, ensure_ascii=False))}]


def assemble(obj, ids, model, generated_at):
  """Model JSON -> contract ``cross`` object, or None when the shape is wrong."""
  if not isinstance(obj, dict):
    return None
  c1, c3 = obj.get('context_01'), obj.get('template_03')
  if not (isinstance(c1, list) and len(c1) == 12 and isinstance(c3, list) and len(c3) == 5):
    return None
  if not all(isinstance(x, str) and x.strip() for x in c1 + c3):
    return None
  return {'video_ids': list(ids), 'generated_at': generated_at, 'model': model,
          'context_01': [{'title': t, 'body': b.strip()} for t, b in zip(sc.CROSS_TITLES_01, c1)],
          'template_03': [{'title': t, 'body': b.strip()} for t, b in zip(sc.CROSS_TITLES_03, c3)]}
