"""Thao tác màn hình cho task GUI. Hai loại: "http" (API /v1/action của gui.local) và "x11" (xdotool trên DISPLAY=:99)."""
import json
import re
import shlex

SIZE = {"http": (1280, 720), "x11": (1280, 800)}
# Tên phím chung (cũng là tên API của gui.local) và keysym tương ứng cho xdotool
ALIAS = {"return": "enter", "escape": "esc", "del": "delete", "control": "ctrl", "page_up": "pageup", "page_down": "pagedown", "pgup": "pageup",
         "pgdn": "pagedown", "minus": "-", "plus": "+", "equal": "=", "slash": "/"}
RENAME = {"left_click": "click", "zoom": "screenshot"}       # tên thao tác model hay gửi nhầm; không sửa thì hỏng cả lượt gọi
KEYSYM = {"enter": "Return", "esc": "Escape", "tab": "Tab", "backspace": "BackSpace", "delete": "Delete", "up": "Up", "down": "Down", "left": "Left",
          "right": "Right", "home": "Home", "end": "End", "pageup": "Prior", "pagedown": "Next", "-": "minus", "+": "plus", "=": "equal", "/": "slash",
          **{f"f{n}": f"F{n}" for n in range(1, 13)}}
API = ("curl -s -m 20 -H \"Authorization: Bearer $(cat /app/.gui_token)\" ")

# Thể lệ: task GUI chỉ được làm qua màn hình. Lệnh shell của model chạm tới mạng, token hay X11 đều bị từ chối.
NOT_VIA_SCREEN = re.compile(r"curl|wget|https?:|\.local\b|gui_token|urllib|http\.client|import requests|socket|/dev/tcp|X11|DISPLAY|xdotool|xclip|xsel"
                            r"|import -window|chromium|/proc/\d|\bnc\b", re.I)

SCREEN_TOOL = {"type": "function", "function": {
    "name": "screen",
    "description": "Thực hiện lần lượt các thao tác trên màn hình ảo rồi trả về ảnh chụp sau cùng. Thêm thao tác screenshot vào giữa để chụp thêm ảnh ở bước đó: xem nhiều dòng, nhiều trang trong MỘT lần gọi (bấm dòng 1, screenshot, bấm dòng 2, screenshot...).",
    "parameters": {"type": "object", "properties": {
        "notes": {"type": "string", "description": "Chép lại những gì vừa đọc được từ ảnh trước mà về sau còn cần: từng điều của quy chế (điều kiện, ngưỡng, mã lý do), số liệu từng đối tượng, việc đã làm xong. Ảnh cũ bị xóa, chỉ ghi chú này còn lại. Không có gì mới thì để rỗng."},
        "actions": {"type": "array", "items": {"type": "object", "properties": {
            "type": {"type": "string", "enum": ["click", "double_click", "drag", "type", "key", "scroll", "wait", "screenshot"]},
            "x": {"type": "number", "description": "0-1000 theo chiều rộng màn hình"},
            "y": {"type": "number", "description": "0-1000 theo chiều cao màn hình"},
            "to_x": {"type": "number"}, "to_y": {"type": "number"},
            "text": {"type": "string", "description": "chữ cần gõ (type); xuống dòng là phím Enter"},
            "keys": {"type": "string", "description": "phím (key), ví dụ 'enter', 'ctrl+l', 'pagedown'"},
            "dy": {"type": "integer", "description": "nấc cuộn dọc (scroll), dương là xuống, -10 đến 10"},
            "dx": {"type": "integer", "description": "cuộn ngang (scroll) khung chứa điểm x, y: 1 là sang hết bên phải, -1 là về hết bên trái"},
            "seconds": {"type": "number"},
            "zoom": {"type": "string", "description": "cho screenshot: chỉ chụp vùng này"}}, "required": ["type"]}},
        "zoom": {"type": "string", "description": "Tùy chọn, cho ảnh sau cùng: chỉ trả về vùng 'x0,y0,x1,y1' (thang 0-1000 của cả màn hình) phóng to để đọc chữ nhỏ."}},
        "required": ["notes", "actions"]}}}


def box(value) -> str:
    """Vùng cắt model gửi ('x0,y0,x1,y1', '[x0, y0, x1, y1]' hay mảng số) về dạng 'x0,y0,x1,y1'; không đủ 4 số thì bỏ."""
    numbers = [min(1000.0, float(n)) for n in re.findall(r"\d+(?:\.\d+)?", str(value or ""))]
    if len(numbers) != 4 or numbers[2] <= numbers[0] or numbers[3] <= numbers[1]:
        return ""
    return ",".join(f"{n:g}" for n in numbers)


def _keys(value) -> list[str]:
    parts = value if isinstance(value, list) else re.findall(r"[^+]+|\+$", str(value))
    names = [str(k).strip().lower() for k in parts]
    return [ALIAS.get(k, k) for k in names]


def _post(body: dict) -> str:
    return API + f"-H 'Content-Type: application/json' -d {shlex.quote(json.dumps(body, ensure_ascii=False))} http://gui.local:8000/v1/action"


def _command(gui: str, action: dict) -> str:
    """Lệnh shell cho một thao tác; KeyError, ValueError khi thiếu hoặc sai tham số."""
    kind, (width, height) = action["type"], SIZE[gui]
    if kind == "triple_click":      # API không có: bấm vào ô rồi chọn hết chữ
        return " && ".join(_command(gui, a) for a in ({**action, "type": "click"}, {"type": "key", "keys": "ctrl+a" if gui == "http" else "ctrl+/"}))
    if kind == "key":
        keys = _keys(action.get("keys") or action["text"])

    def point(x="x", y="y"):
        px, py = float(action[x]), float(action[y])
        if not (0 <= px <= 1000 and 0 <= py <= 1000):
            raise ValueError("tọa độ phải theo thang 0-1000")
        return min(width - 1, round(px * width / 1000)), min(height - 1, round(py * height / 1000))

    if kind == "wait":
        return f"sleep {min(10.0, max(0.1, float(action.get('seconds') or 1)))}"
    if kind == "scroll":
        x, y = point() if "x" in action else (width // 2, height // 2)
        if action.get("dx"):
            if gui == "http":
                raise ValueError("trình duyệt không cuộn ngang bằng dx: bấm vào trang rồi dùng phím right, left")
            return f"python3 /opt/harness/cuon.py {x} {y} {1 if int(action['dx']) > 0 else -1} 0"
        dy = max(-10, min(10, int(action["dy"]))) or 1
    if gui == "http":
        if kind == "type":      # API không coi \\n là Enter
            parts = [[{"type": "type", "text": line}] if line else [] for line in str(action["text"]).split("\n")]
            return " && ".join(_post(b) for i, part in enumerate(parts) for b in [{"type": "key", "keys": ["enter"]}] * (i > 0) + part) or "true"
        body = {"type": kind}
        if kind in ("click", "double_click", "drag"):
            body["x"], body["y"] = point()
        if kind == "drag":
            body["to_x"], body["to_y"] = point("to_x", "to_y")
        elif kind == "key":
            body["keys"] = ["=" if k == "+" else k for k in keys]       # API không nhận phím +, ctrl+= cũng phóng to
        elif kind == "scroll":
            body.update(x=x, y=y, dy=dy)
        return _post(body)
    if kind == "type":      # xdotool type làm À, É, Ô... (bảng Latin-1) thành chữ thường, nên gõ riêng các chữ đó kèm Shift
        parts = enumerate(re.split("([À-ÖØ-Þ])", action["text"]))
        return " && ".join(f"xdotool key --delay 25 shift+U{ord(part):04X}" if i % 2 else f"xdotool type --delay 25 -- {shlex.quote(part)}"
                           for i, part in parts if part) or "true"
    if kind == "key":
        return f"xdotool key -- {shlex.quote('+'.join(KEYSYM.get(k, k) for k in keys))}"
    if kind == "scroll":
        return f"python3 /opt/harness/cuon.py {x} {y} 0 {dy}"
    x, y = point()
    if kind == "drag":
        to_x, to_y = point("to_x", "to_y")
        return f"xdotool mousemove {x} {y} mousedown 1 sleep 0.1 mousemove {to_x} {to_y} sleep 0.1 mouseup 1"
    return f"xdotool mousemove {x} {y} click {'--repeat 2 --delay 80 ' if kind == 'double_click' else ''}1"


PRESS = "click", "double_click", "triple_click", "drag"


def take(gui: str, path: str) -> str:
    return API + f"http://gui.local:8000/v1/screenshot -o {path}" if gui == "http" else f"import -window root {path} 2>/dev/null"


def screenshot_command(gui: str, area: str = "", mark: str = "") -> str:
    return f"{take(gui, '/tmp/man_hinh.png')}; img /tmp/man_hinh.png 1 {shlex.quote(area)} " + ("thuoc" if area else f"vuong {mark}")


def script(gui: str, actions: list[dict], max_images: int) -> str:
    """Gộp cả chuỗi thao tác và ảnh chụp vào một lệnh, vì mỗi lần exec tốn gần một giây. Đầu ra chia đoạn bằng các dòng
    '@@ANH số vùng' (theo sau là base64), '@@BAM số x,y' (ảnh nhỏ quanh lần bấm cuối), '@@LOI số nội dung' (rồi ảnh, rồi dừng),
    '@@CUON số HET|CON|KHONG' (kết quả cuộn trên X11) và '@@DUNG số' (hết lượt ảnh)."""
    actions = [{**a, "type": RENAME.get(a["type"], a["type"])} for a in actions]
    lines = ["exec 2>&1", f'loi() {{ echo; echo "@@LOI $1 $(printf %s "$2" | tr "\\n" " " | cut -c1-300)"; {screenshot_command(gui)}; exit 0; }}']
    shots, mark, near = 0, "", ""
    last = max([n for n, a in enumerate(actions, 1) if a["type"] in PRESS], default=0)
    for number, action in enumerate(actions, 1):
        if action["type"] == "screenshot":
            shots, area = shots + 1, box(action.get("zoom"))
            lines.append(f"sleep 0.6; echo; echo '@@ANH {number} {area}'; {screenshot_command(gui, area, mark)}")
            if shots == max_images and number < len(actions):
                lines.append(f"echo; echo '@@DUNG {number}'")
                break
            continue
        try:
            command = _command(gui, action)
        except (KeyError, ValueError, TypeError) as e:
            lines.append(f"loi {number} {shlex.quote(f'thiếu hoặc sai tham số: {e}')}")
            break
        if action["type"] in PRESS:
            x, y = float(action["x"]), float(action["y"])
            if gui == "x11":       # màn hình http đã thấy con trỏ chuột
                mark = f"{x:g},{y:g}"
            if number == last:      # chụp ngay trước lần bấm cuối: phóng to chỗ đó thì model thấy mình bấm trúng hay trượt, dù trang đã đổi sau khi bấm
                area = ",".join(f"{v:g}" for v in (max(0, x - 80), max(0, y - 70), min(1000, x + 80), min(1000, y + 70)))
                lines.append(take(gui, "/tmp/truoc_bam.png"))
                near = f"echo; echo '@@BAM {number} {x:g},{y:g}'; img /tmp/truoc_bam.png 1 {area} thuoc {x:g},{y:g}"
        line = f"""r=$({command} 2>&1) || loi {number} "$r"; case "$r" in *'"error"'*) loi {number} "$r";; esac; sleep 0.25"""
        if gui == "x11" and action["type"] == "scroll":
            line += f'; echo; echo "@@CUON {number} $r"'
        lines.append(line)
    return "\n".join([*lines, near])
