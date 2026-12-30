"""cuon: cuộn khung trên màn hình X11 chứa điểm x y, in ra HET, CON (còn phần chưa hiện) hoặc KHONG (không cuộn được khung này).
Dùng: python3 cuon.py x y dx dy (dx khác 0: sang tận cùng phải hoặc trái; dy: số nấc, dương là xuống).

Khung ảnh của Tk không nhận bánh xe, chỉ thanh cuộn của nó nhận, và model hay nhìn nhầm phần tối của thanh là nút cuộn nên kéo mãi.
Vì vậy: lăn thử tại điểm đã cho, không ăn thì rà sang phải (cuộn dọc) hoặc xuống dưới (cuộn ngang) để tìm thanh cuộn. Chỉ tính là
cuộn được khi dải màn hình đi qua điểm x y đổi; nếu chỗ khác đổi (bánh xe làm đổi giá trị ô chọn) thì lăn trả lại và dừng rà."""
import json
import os
import subprocess
import sys
import time
from pathlib import Path

from PIL import ImageChops, ImageGrab

MEMO = Path("/tmp/.thanh_cuon")      # chỗ thanh cuộn tìm được lần trước, để lần sau khỏi rà
x, y, dx, dy = map(int, sys.argv[1:5])
forward, back = ((7, 6) if dx > 0 else (6, 7)) if dx else ((5, 4) if dy > 0 else (4, 5))
axis = "ngang" if dx else "doc"


def shot():
    return ImageGrab.grab(xdisplay=os.environ.get("DISPLAY", ":99")).convert("RGB")


width, height = shot().size
band = (0, max(0, y - 120), width, min(height, y + 120)) if dx else (max(0, x - 120), 0, min(width, x + 120), height)


def moved(changed) -> bool:
    """Vùng đổi hẹp hơn 7 pixel là con trỏ nhấp nháy trong ô nhập, không phải khung cuộn."""
    box = changed.getbbox()
    return bool(box) and box[2] - box[0] > 6 and box[3] - box[1] > 6


def wheel(spot, button, times=1) -> str:
    """Lăn bánh xe: 'khung' nếu dải qua điểm x y đổi, 'khac' nếu chỉ chỗ khác đổi, '' nếu đứng yên."""
    at = (x, spot) if dx else (spot, y)
    subprocess.run(["xdotool", "mousemove", *map(str, at if spot else (x, y))])
    time.sleep(0.03)        # đợi hiệu ứng rê chuột vẽ xong rồi mới lấy ảnh so
    before = shot()
    subprocess.run(["xdotool", "click", "--repeat", str(times), "--delay", "10", str(button)])
    time.sleep(0.06)
    changed = ImageChops.difference(before, shot())
    return "khung" if moved(changed.crop(band)) else "khac" if moved(changed) else ""


def test(spot, button) -> str:
    """Lăn thử một nấc, trả lại như cũ nếu không phải khung cần cuộn hoặc chỉ là lăn lùi để dò."""
    hit = wheel(spot, button)
    if hit == "khac" or hit and button == back:
        wheel(spot, back if button == forward else forward)
    return hit


def find():
    """(chỗ lăn được khung, còn cuộn tới được hay không); spot 0 là chính điểm x y."""
    memo = json.loads(MEMO.read_text()).get(axis) if MEMO.exists() else None
    for spot in (0, memo):
        if spot is not None:
            for button in (forward, back):
                if test(spot, button) == "khung":
                    return spot, button == forward
    end = height if dx else width
    for button in (forward, back):
        for spot in range((y if dx else x) + 10, end, 10):
            hit = test(spot, button)
            if hit == "khung":
                return spot, button == forward
            if hit:
                end = spot
                break
    return None, False


spot, more = find()
if spot is None:
    sys.exit(print("KHONG"))
if spot:
    MEMO.write_text(json.dumps({**(json.loads(MEMO.read_text()) if MEMO.exists() else {}), axis: spot}))
if more:
    # Trên thanh cuộn, một nấc đã là nửa khung: đi nhiều hơn hai nấc là nhảy qua phần chưa xem
    left = 30 if dx else (abs(dy) if not spot else 2 if abs(dy) > 4 else 1) - 1
    while left > 0 and wheel(spot, forward, 1 if dx or spot else left) == "khung":
        left = left - 1 if dx or spot else 0
    more = test(spot, forward) == "khung"
    if more:
        wheel(spot, back)
print("CON" if more else "HET")
