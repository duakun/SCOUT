# SCOUT Global Radar — bản web công khai

Trang dashboard tĩnh, tự quét gaming trend mỗi ngày lúc 09:00 (giờ VN) bằng GitHub Actions và đăng lên GitHub Pages.
Người xem chỉ cần mở link: không đăng nhập, không cần API key.

## Cách hoạt động

1. GitHub Actions chạy `collector.py` theo lịch (`.github/workflows/scan.yml`).
2. API key YouTube lấy từ GitHub Secret `YOUTUBE_API_KEY`, chỉ dùng trong lúc quét. Workflow từ chối đăng nếu key lọt vào trang.
3. Kết quả (`data/state.json`, `data/bootstrap.js`, `data/history.json`) được đăng lên GitHub Pages, không commit vào git.
   Lần quét sau tải lại kết quả cũ từ chính trang đã đăng để giữ vòng xoay quốc gia và lịch sử lượt xem.
4. Mỗi lần chạy commit một file nhỏ `last_scan.json`, để GitHub không tự tắt lịch sau 60 ngày.

## Cài đặt một lần

1. Tạo repo **public** mới trên GitHub (không tick thêm README), rồi đẩy thư mục này lên.
2. Settings → Secrets and variables → Actions → New repository secret: tên `YOUTUBE_API_KEY`, giá trị là key YouTube Data API v3.
   Key không được giới hạn theo IP hay website, vì máy chạy là máy chủ của GitHub. Giới hạn theo API (chỉ YouTube Data API v3) thì được.
3. Settings → Pages → Build and deployment → Source: **GitHub Actions**.
4. Actions → SCOUT daily scan → Run workflow để quét lần đầu. Link trang hiện ở bước deploy, dạng `https://<tên-github>.github.io/<tên-repo>/`.

## Lưu ý

- Mỗi lần quét tốn khoảng 3.140 unit quota YouTube (hạn mức miễn phí 10.000/ngày). Nếu Mac vẫn chạy SCOUT local bằng cùng key, tổng quota có thể vượt hạn mức: hãy tắt lịch trên Mac hoặc dùng key khác.
- Lịch của GitHub có thể trễ vài phút đến vài chục phút.
- Google Trends đôi khi chặn tần suất (HTTP 429) với IP máy chủ đám mây; phần YouTube không bị ảnh hưởng.
- Chạy local vẫn được: `python3 server.py` rồi mở `http://127.0.0.1:8765`.

## Phân tích video bằng AI

`analyzer.py` (thư mục `analysis/`) xem video thật trong bảng xếp hạng bằng Google Gemini API (free tier) rồi ghi kết quả tĩnh vào `data/analysis/`. Trang chỉ đọc file có sẵn: đổi bộ lọc không bao giờ gọi AI. Hợp đồng dữ liệu: `analysis/CONTRACT.md`.

AI chỉ dùng để lọc, không viết báo cáo. Một lượt gọi/video trả về bản ghi quan sát JSON có mốc thời gian; bộ luật cố định `analysis/rules.py` gắn 2 nhãn:
- **Loại video** (bộ lọc "Loại video", mặc định "Đúng loại"): `creator` (Short có creator/người thật), `gameplay` (Short gameplay game casual), `ad` (quảng cáo game), `other` (không phải game, game core/PC/console, trailer, không thấy gameplay). Mặc định trang chỉ hiện video Short (≤180 s) không bị AI xếp `other`; video dài luôn bị ẩn ở mặc định và không bao giờ được gửi cho AI.
- **Loại game** (bộ lọc "Loại game"): `Hyper-casual`, `Hybrid-casual`, `Casual` hoặc `Uncertain`, chỉ dựa trên bằng chứng gameplay; không dùng hook, độ viral, lượt xem hay số liệu nào.
- Chọn video giống mặc định của `#rank`: top 30 video Short của 7 ngày, rồi 24 giờ, rồi 30 ngày. YouTube gửi thẳng URL công khai. bilibili/AcFun/CHZZK cần `yt-dlp` và `ffmpeg` (tải ≤480p, cắt ≤5 phút, xoá ngay sau khi dùng); thiếu công cụ thì video được đánh dấu `blocked` (thử lại tối đa mỗi ngày một lần). CHZZK clip không tải được.
- Video dài hơn 600 s chỉ được xem đoạn 0–180 s và 2 phút ở giữa (`limited_footage`).
- Cache theo id + model + prompt + phiên bản bộ luật: video đã xong không bị phân tích lại. Video đăng lại (cùng tiêu đề chuẩn hoá hoặc thumbnail gần giống, lệch ≤2 s) dùng lại kết quả của bản gốc và không được tính là bằng chứng độc lập.

**Secret:** tên `GEMINI_API_KEY` (GitHub Secret hoặc biến môi trường). Chạy local có thể để key trong `~/.scout_global/gemini_api_key`. Key chỉ gửi qua header `x-goog-api-key`, không bao giờ được in ra hay ghi vào file.

**Lệnh local:**

```bash
python3 analyzer.py --dry-run                 # không gọi mạng: danh sách ứng viên + việc sẽ làm
python3 analyzer.py --list-models             # xem ID model thật mà key dùng được
python3 analyzer.py --ids yt-abc,yt-def       # thử vài video (PoC)
python3 analyzer.py --max-calls 10            # chạy giới hạn 10 lượt gọi model
python3 analyzer.py --check-gemma gemma-…     # 1 yêu cầu ảnh tới Gemma, in kết quả thô
python3 -m unittest discover -s tests         # test offline
```

Lưu ý: chạy local (kể cả `--ids`) sẽ ghi đè `data/analysis/index.json` và `reports.json` (vốn là file giữ chỗ rỗng trong repo). Không commit hai file này; trả lại bản giữ chỗ bằng `git checkout -- data/analysis/index.json data/analysis/reports.json`. `jobs.json` (cache đầy đủ) và `last_run.json` đã nằm trong `.gitignore`. `index.json`/`reports.json` chỉ chứa video còn trong `data/state.json` (cộng bản gốc của video trùng); `jobs.json` giữ toàn bộ cache nên video quay lại bảng xếp hạng không bị phân tích lại.

`config.json` → `analysis`: `model` (mặc định `gemini-3.8-flash`, chọn sau PoC; ID được kiểm tra lúc chạy, sai ID thì thoát mã 2. Gói miễn phí khoảng 20 request/ngày nên `max_calls` = 15, video còn lại để `pending` cho lượt sau), `rpm`, `max_calls`, `top_n`, `long_video_threshold_s`, `windows`, `max_trim_s`.

**Giới hạn:** hạn mức free tier (RPM/RPD/TPM) phụ thuộc project Google AI Studio của bạn và có thể đổi; tool dừng gọn khi hết hạn mức ngày và để các video còn lại ở `pending` cho lần chạy sau. Mặc định tối đa 30 lượt gọi/lần chạy, 10 lượt/phút. Gemini chỉ đọc được video YouTube công khai. Kết quả là phân loại dựa trên footage nhìn thấy, không phải phân loại chính thức của game; `Uncertain` nghĩa là đã xem nhưng chưa đủ bằng chứng. Video quảng cáo có thể không phản ánh gameplay thật nên luôn có độ tin cậy thấp.
