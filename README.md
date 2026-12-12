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
