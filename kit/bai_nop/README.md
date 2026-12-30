# Harness Track 2

Lớp agent: `harness.agent:HarnessAgent` (ghi trong `submission.json`).

Dựng image, chạy trong thư mục chứa file này:

```bash
docker build --platform linux/amd64 -t harness:v1 .
```

Image dùng Python 3.12, cài `harbor==0.27.0` từ `requirements.txt`, mã harness nằm trong `/harness/harness` (`WORKDIR` là `/harness`).
Địa chỉ gateway, key và tên model do Harbor truyền vào lúc chạy, không nằm trong mã hay image.

## Cách hoạt động

- `harness/agent.py`: vòng lặp gọi công cụ. Ba công cụ: `shell`, `view` (ảnh, trang PDF), `screen` (chỉ với task GUI: chuột, bàn phím, ảnh chụp). Xong việc thì tự kiểm một lượt.
  - Mô hình chính là `v-pro`. Lượt nào `v-pro` hết hạn mức phút (mã 429) thì chuyển sang `v-flash`, trừ task GUI, các lượt rà soát và mọi lượt sau khi đã bắt đầu ghi dữ liệu; hai loại lượt sau cũng nhờ `v-flash` khi `v-pro` bị chặn quá 90 giây.
  - Tệp PDF quét 1–2 trang trong `/app/files` được `v-flash` chép sẵn thành chữ vào đề bài.
  - `view` kèm câu hỏi đọc hàng loạt tới 120 trang bằng `v-flash`, trả về bản chép nguyên văn; từ 3 ảnh trở xuống thì trả kèm ảnh gốc để `v-pro` tự đối chiếu.
  - Task web: lần ghi đầu tiên bị giữ lại, model rà soát rồi mới được gửi. Nội dung tiếng Việt viết không dấu, hoặc địa chỉ email chưa từng hiện ra trong dữ liệu đã đọc, bị giữ lại một lần để viết lại.
  - Mỗi lần gọi `shell`, model ghi vào ô `notes` những điều vừa chốt; ô này được giữ lại, còn phần suy luận, ảnh và kết quả lệnh cũ bị bỏ dần khỏi ngữ cảnh.
  - Tới giây 430 nhắc hoàn tất, tới giây 570 dừng.
- `harness/screen.py`: đổi thao tác của model sang API màn hình của `gui.local` hoặc xdotool. Sau mỗi lần bấm trả kèm ảnh nhỏ phóng to chỗ vừa bấm, có dấu điểm bấm và thước tọa độ.
- `harness/prompts.py`: lời nhắc.
- `harness/container/`: các lệnh `web` (trang HTML, trang JavaScript và API JSON; có thể `from web import trang, gui`), `doc`, `img`, tệp `cuon.py` (cuộn khung trên màn hình X11) và gói Python, được tải vào container của task khi bắt đầu, cài ngoại tuyến.

Đổi mô hình hoặc mức suy nghĩ khi thử: `--ak main=v-flash`, `--ak effort=low`.

## Thành phần bên ngoài

| Thành phần | Phiên bản | Giấy phép | Nơi dùng |
|---|---|---|---|
| harbor | 0.27.0 | Apache-2.0 | image harness |
| openai | 3.76.1 | Apache-2.0 | image harness |
| openpyxl | 3.1.5 | MIT | container của task |
| et_xmlfile | 2.0.0 | MIT | container của task |
| python-docx | 1.2.0 | MIT | container của task |
| lxml | 6.2.1 | BSD-3-Clause | container của task |
| pillow | 13.0.0 | MIT-CMU | container của task |
| typing_extensions | 4.16.0 | PSF-2.0 | container của task |
