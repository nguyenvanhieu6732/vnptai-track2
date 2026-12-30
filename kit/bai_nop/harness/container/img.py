"""img: in ảnh JPEG base64 của một tệp ảnh hoặc một trang PDF. Dùng: img tệp trang "x0,y0,x1,y1" (vùng cắt 0-1000) [vuong|thuoc ["x,y"]].

vuong: ép ảnh về đúng 1000x1000 để pixel trùng thang tọa độ 0-1000. Với ảnh màn hình nguyên cỡ, model hay trả lẫn pixel
và thang 0-1000 nên bấm trượt (đo 48 lần bấm: 31 trúng với ảnh gốc, 39 với ảnh vuông).
thuoc: thêm thước ở mép trái và mép dưới của vùng cắt, ghi tọa độ thang 0-1000 của cả màn hình.
x,y: vẽ dấu thập hồng hở giữa tại chỗ vừa bấm, vì model bấm trượt vài pixel mà không biết."""
import base64
import io
import subprocess
import sys

from PIL import Image, ImageChops, ImageDraw, ImageFont, ImageOps

path, page, crop = sys.argv[1], sys.argv[2], [float(v) for v in sys.argv[3].split(",")] if sys.argv[3] else None
if path.lower().endswith(".pdf"):
    dpi = "250" if crop else "160"
    done = subprocess.run(["pdftoppm", "-r", dpi, "-f", page, "-l", page, "-png", path], capture_output=True)
    if not done.stdout:
        sys.exit(f"không có trang {page}: {done.stderr.decode(errors='replace')[:200]}")
    image = Image.open(io.BytesIO(done.stdout)).convert("RGB")
    # cắt lề trống để chữ to hơn trong cùng cỡ ảnh
    image = image.crop(ImageChops.difference(image, Image.new("RGB", image.size, image.getpixel((0, 0)))).getbbox())
else:
    image = Image.open(path)
image = ImageOps.exif_transpose(image).convert("RGB")
if crop:
    x0, y0, x1, y1 = crop
    image = image.crop((int(x0 * image.width / 1000), int(y0 * image.height / 1000),
                        int(x1 * image.width / 1000), int(y1 * image.height / 1000)))
mode, mark = (sys.argv[4:] + ["", ""])[:2]
if mode == "vuong":
    image = image.resize((1000, 1000), Image.LANCZOS)
longest = max(image.size)
scale = 1500 / longest if longest > 1500 else min(3, 1100 / longest) if longest < 1000 else 1
if scale != 1:
    image = image.resize((max(1, round(image.width * scale)), max(1, round(image.height * scale))), Image.LANCZOS)
left, top, right, bottom = crop or (0, 0, 1000, 1000)
wide, high = image.width / (right - left), image.height / (bottom - top)       # pixel trên một đơn vị tọa độ
if mark:
    x, y = (float(v) for v in mark.split(","))
    x, y, draw = (x - left) * wide, (y - top) * high, ImageDraw.Draw(image)
    for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1)):
        draw.line([(x + 5 * dx, y + 5 * dy), (x + 13 * dx, y + 13 * dy)], fill=(255, 0, 200), width=2)
if mode == "thuoc":
    board, font = Image.new("RGB", (image.width + 44, image.height + 24), "white"), ImageFont.load_default(16)
    board.paste(image, (44, 0))
    draw = ImageDraw.Draw(board)
    step = next(s for s in (10, 20, 50, 100, 200) if max(right - left, bottom - top) / s <= 12)
    for v in range(0, 1001, step):
        if left <= v <= right:
            draw.line([(44 + (v - left) * wide, image.height), (44 + (v - left) * wide, image.height + 6)], fill="black", width=2)
            draw.text((44 + (v - left) * wide, image.height + 7), str(v), "black", font, "ma")
        if top <= v <= bottom:
            draw.line([(37, (v - top) * high), (43, (v - top) * high)], fill="black", width=2)
            draw.text((34, (v - top) * high), str(v), "black", font, "rm")
    image = board
out = io.BytesIO()
image.save(out, "JPEG", quality=88)
print(base64.encodebytes(out.getvalue()).decode())
