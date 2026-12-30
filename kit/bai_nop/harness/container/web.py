"""web: xem và thao tác trang quản trị dạng văn bản gọn, tự gửi cookie phiên trong /app/.session.

  web /duong/dan [/duong/dan2 ...]        mở (GET) một hoặc nhiều trang
  web /duong/dan ten=giatri ten2=giatri   gửi form (POST)
  web POST /duong/dan                     gửi form chỉ có nút bấm
Đường dẫn có /api/ thì gửi JSON: web /api/... ten=giatri, hoặc nguyên một đối tượng: web /api/... '{"a": [1]}'.
Tệp không phải HTML được lưu vào /tmp/tai_ve/.
Trong python: from web import trang, gui
  trang("/duong/dan") -> {"truong": {tên: giá trị}, "bang": [[{cột: ô}, ...], ...], "chu": toàn văn}; API JSON thì trả thẳng dữ liệu
  gui("/duong/dan", {"ten": "giatri"}) -> gửi form (POST), trả về như trang()
"""
import json
import os
import re
import signal
import sys
import urllib.error
import urllib.parse
import urllib.request
from html.parser import HTMLParser
from pathlib import Path

BASE = os.environ.get("WEB_BASE", "")
PAGE_NUMBER = re.compile(r"[?&](?:trang|page|p|offset)=\d")
WRONG_FIELD = "\nKhông lưu được thì xem lại tên trường: phải chép nguyên văn từ dòng [FORM ...] của trang, kể cả ngoặc vuông (MOI[MA] khác MA)."
CHECKED = set()     # (đường dẫn, tham số) đã đối chiếu trong lần chạy này
SEEN = Path("/tmp/.ten_truong")     # tên trường trong các form đã xem, mỗi dòng một tên
BLOCK = {"p", "h1", "h2", "h3", "h4", "h5", "h6", "div", "li", "ul", "ol", "blockquote", "table", "tr", "section",
         "article", "header", "footer", "nav", "dl", "dt", "pre", "fieldset", "main", "aside"}


class Page(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.out, self.skip, self.href, self.link, self.select, self.patterns, self.scripts, self.links = [], 0, None, [], None, [], [], []

    def add(self, text):
        (self.link if self.href is not None else self.out).append(text)

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        name, value = a.get("name"), a.get("value") or ""
        if tag in ("style", "script"):
            self.skip += 1
            if a.get("src"):
                self.scripts.append(a["src"])
        elif tag == "title":
            self.out.append("# ")
        elif tag in BLOCK or tag == "br":
            self.out.append("\n\f\n" if tag == "table" else "\n")       # \f đánh dấu đầu bảng cho rows()
        elif tag in ("td", "th"):
            self.out.append(" | ")
        elif tag in ("s", "del", "strike"):
            self.add("~~")
        elif tag == "a":
            self.href, self.link = a.get("href") or "", []
            self.links.append(self.href)
        elif tag == "img":
            self.add(f"[ảnh {a.get('src', '')} {a.get('alt', '')}]")
        elif tag == "form":
            self.out.append(f"\n[FORM {(a.get('method') or 'get').upper()} {a.get('action') or '(trang này)'}: ")
        elif tag == "input":
            kind = a.get("type", "text")
            if kind in ("checkbox", "radio"):
                self.add(f"{name}={value or 'on'}({kind}{', đang chọn' if 'checked' in a else ''}) ")
            elif name:
                self.add(f'{name}="{value}"({kind}{", bắt buộc" if "required" in a else ""}{", mẫu " + a["placeholder"] if a.get("placeholder") else ""}) ')
            elif value:
                self.add(f"<{value}> ")
        elif tag == "textarea":
            self.add(f"{name}(nhiều dòng)=")
        elif tag == "select":
            self.select = []
            self.add(f"{name}=chọn(")
        elif tag == "option" and self.select is not None:
            self.select.append([a.get("value"), "selected" in a, ""])
        elif tag == "button":
            self.add(f"{name}={value} <" if name else "<")

    def handle_endtag(self, tag):
        if tag in ("style", "script"):
            self.skip -= 1
        elif tag == "dt":
            self.out.append(": ")
        elif tag in ("title", "dd") or tag in BLOCK:
            self.out.append("\n")
        elif tag in ("s", "del", "strike"):
            self.add("~~")
        elif tag == "a" and self.href is not None:
            text, href, self.href = "".join(self.link).strip(), self.href, None
            plain = urllib.parse.unquote(href)
            if text and plain.endswith(text) and (len(text) > 3 or text.isdigit()):      # liên kết tận cùng bằng chính mã, số trang: chỉ in mẫu một lần
                pattern = plain[:-len(text)] + ("<tên tệp>" if "." in text else "<mã>")     # ghi <mã> cho cả tệp thì model điền mã thư vào
                if pattern not in self.patterns:
                    self.patterns.append(pattern)
                self.out.append(f" {text} ")
            else:
                self.out.append(f" {text}[{plain}] ")
        elif tag == "span":
            self.add(" ")
        elif tag == "form":
            self.out.append("]\n")
        elif tag == "button":
            self.add("> ")
        elif tag == "select" and self.select is not None:
            options = [(f"{v}: {t.strip()}" if v not in (None, t.strip()) else t.strip()) + ("*" if s else "") for v, s, t in self.select]
            self.select = None
            self.add(" / ".join(options) + ") ")

    def handle_data(self, data):
        if self.skip:
            return
        if self.select:
            self.select[-1][2] += data
        else:
            self.add(re.sub(r"\s+", " ", data))

    def text(self):
        lines = [re.sub(r" {2,}", " ", line).strip().removeprefix("| ") for line in "".join(self.out).split("\n")]
        return "\n".join([f"(mẫu liên kết: web '{p}')" for p in self.patterns] + [line for line in lines if line])

    def rows(self):
        """Mỗi bảng là danh sách dict theo tên cột (dòng đầu của bảng)."""
        tables = []
        for part in "".join(self.out).split("\f")[1:]:
            cells = [[c.strip() for c in line.strip()[1:].split("|")] for line in part.split("\n") if line.strip().startswith("|")]
            tables.append([dict(zip(cells[0], row)) for row in cells[1:]])
        return [t for t in tables if t]

    def fields(self):
        """Mọi mục dạng 'Tên: giá trị' ngoài bảng; vài mục trên một dòng thì cách nhau bằng ' · '."""
        parts = [p.strip().split(":", 1) for line in self.text().split("\n") if " | " not in line and not line.startswith(("[", "(", "#"))
                 for p in line.split(" · ") if ": " in p]
        return {k.strip(): v.strip() for k, v in reversed(parts)}       # trùng tên thì giữ mục đầu tiên


def fix_names(data):
    """Tên trường chỉ lệch chữ hoa hay gạch dưới thì lấy theo form đã xem: phần mềm báo lỗi lạc hướng (gửi SKU thay vì sku thì báo "không có mã hàng")."""
    pairs, known = list(data.items() if isinstance(data, dict) else data or []), SEEN.read_text("utf-8").split("\n") if SEEN.exists() else []
    same = lambda name: re.sub(r"[\W_]", "", name).lower()
    right = {same(name): name for name in known}
    fixed = [(name if name in known else right.get(same(name), name), value) for name, value in pairs]
    for old, new in {(a, b) for (a, _), (b, _) in zip(pairs, fixed) if a != b}:
        print(f"(tên trường {old} đã sửa thành {new} theo form của trang)", file=sys.stderr)
    return fixed


def request(url, data=None, post=False):
    """Gửi yêu cầu, trả về (reply, địa chỉ đầy đủ, nội dung)."""
    if post and not Path("/tmp/.da_ra_soat").exists():      # harness tạo tệp này sau khi cho model rà soát
        sys.exit(f"@@CHUA_GUI {url}")
    full = urllib.parse.quote(urllib.parse.urljoin(BASE, url).split("#")[0], safe="/:?&=%#+,;@!$'()*~[]")
    is_api = "/api/" in full
    if post and not is_api:
        data = fix_names(data)
    body = None
    if post:
        body = json.dumps(data if isinstance(data, dict) else dict(data or []), ensure_ascii=False).encode() if is_api else urllib.parse.urlencode(data or []).encode()
    req = urllib.request.Request(full, data=body, headers={"Accept": "application/json", "Content-Type": "application/json"} if is_api else {})
    cookie = Path("/app/.session")
    if cookie.is_file():
        req.add_header("Cookie", cookie.read_text().strip())
    try:
        reply = urllib.request.urlopen(req, timeout=30)
    except urllib.error.HTTPError as e:
        reply = e
    if post:        # harness đưa nhật ký này cho model ở lượt tự kiểm cuối
        with open("/tmp/.da_gui", "a", encoding="utf-8", errors="replace") as log:
            print("POST", url, str(data or "")[:400], "-> HTTP", reply.status, file=log)
    body = reply.read()
    if b"<form" in body:
        with SEEN.open("a", encoding="utf-8") as seen:
            print(*re.findall(r"""\sname=["']?([^"'\s>]+)""", body.decode("utf-8", "replace")), sep="\n", file=seen)
    return reply, full, body


def warn_more(url, full, post, links=(), data=None):
    """Báo khi danh sách còn trang sau mà địa chỉ chưa nêu số trang: model hay lấy trang đầu rồi kết luận là không có."""
    if post or PAGE_NUMBER.search(full):
        return
    more = next((x for x in links if PAGE_NUMBER.search(x) and urllib.parse.urljoin(full, x).split("?")[0] == full.split("?")[0]), None)
    if isinstance(data, dict):
        got = max((len(v) for v in data.values() if isinstance(v, list)), default=0)
        if data.get("nextOffset") or isinstance(data.get("total"), int) and 0 < got < data["total"]:
            more = f"mới có {got}/{data.get('total', '?')} mục, thêm offset={data.get('nextOffset') or got}"
    if more:
        print(f"CHÚ Ý: {url} chia nhiều trang, đây mới là trang đầu ({more}). Đọc hết các trang rồi mới lọc, đếm hay kết luận là không có.", file=sys.stderr)


def parse(body):
    page = Page()
    page.feed(body.decode("utf-8", "replace"))
    return page


def size(page):
    """Số dòng trong các bảng, hoặc số bản ghi của danh sách JSON."""
    return sum(map(len, page.rows())) or max(page.text().count('{"') - 1, 0)


def no_effect(full, post, body):
    """Phần mềm lặng lẽ bỏ qua tham số sai tên hay ngày sai cách ghi, và trả lại trang cuối khi số trang vượt quá: gọi lại không có tham số đó
    (hoặc lùi một trang) để đối chiếu, thấy y hệt thì báo. Trả về True nếu đã hết trang."""
    head, _, query = full.partition("?")
    parts = [p for p in query.split("&") if p] if not post else []
    for i, part in enumerate(parts):
        key, _, value = part.partition("=")
        paging = key in ("trang", "page", "p") and value.isdigit()
        if not value or key == "offset" or (int(value) < 2 if paging else (head, key) in CHECKED):
            continue
        CHECKED.add((head, key))
        previous = [f"{key}={int(value) - 1}"] if paging else []
        try:
            other = parse(request(head + "?" + "&".join(parts[:i] + previous + parts[i + 1:]))[2])
        except OSError:
            continue
        plain = urllib.parse.unquote_plus(value)
        if any(f"{key}={plain}" in urllib.parse.unquote_plus(x) for x in other.links):      # tham số chọn mục trên thanh điều hướng, không phải bộ lọc
            continue
        echo = rf"""&{re.escape(key)}=[^&']*|\b{re.escape(key)}="[^"]*"\([^)]*\) ?"""     # trang nhắc lại tham số trong liên kết và ô lọc
        mine, theirs = (re.sub(echo, "", p.text().replace("?", "&")) for p in (parse(body), other))
        if mine == theirs:
            print(f"CHÚ Ý: {key}={plain} không có tác dụng, " + ("kết quả y hệt trang trước: đã hết trang, hoặc sai tên tham số phân trang." if paging else
                  "bỏ đi kết quả vẫn y hệt: sai tên tham số hoặc sai cách ghi nên bị phần mềm lặng lẽ bỏ qua (hoặc mọi dòng đều khớp sẵn). Xem lại tên và mẫu ghi của ô lọc."), file=sys.stderr)
            if paging:
                return True
        elif size(other) and not size(parse(body)) and not re.search(rf"^# .*{re.escape(plain)}", parse(body).text(), re.M):      # tiêu đề nêu đúng mã: trang chi tiết
            print(f"CHÚ Ý: {key}={plain} làm danh sách rỗng. Xem cột đó trên trang không lọc ghi thế nào (mã hay chữ, dạng ngày) trước khi kết luận là không có.", file=sys.stderr)
    return False


def save(name, body):
    path = Path("/tmp/tai_ve") / Path(name).name
    path.parent.mkdir(exist_ok=True)
    path.write_bytes(body)
    return path


def gui(url, data=None):
    got = trang(url, data or {}, True)      # in một dòng kết quả: model quên print thì tưởng chưa gửi rồi gửi lần hai
    print(f"đã gửi {url}:", (got["chu"] if isinstance(got, dict) and "chu" in got else json.dumps(got, ensure_ascii=False))[:300].replace("\n", " | "), file=sys.stderr)
    return got


def trang(url, data=None, post=False):
    reply, full, body = request(url, data, post)
    if reply.status >= 400:
        page = reply.headers.get_content_type() == "text/html"
        raise RuntimeError(f"{url}: HTTP {reply.status} {(parse(body).text() if page else body.decode('utf-8', 'replace'))[:600]}" + WRONG_FIELD * (page and post))
    done = no_effect(full, post, body)
    if reply.headers.get_content_type() == "application/json":
        warn_more(url, full, post, data=(value := json.loads(body)))
        return {k: [] if isinstance(v, list) else v for k, v in value.items()} if done and isinstance(value, dict) else value
    page = parse(body)
    warn_more(url, full, post, page.links)
    return {"truong": page.fields(), "bang": [] if done else page.rows(), "chu": page.text()}      # hết trang thì bảng rỗng, để vòng lặp dừng đúng


def api_list(source):
    """Các lời gọi API trong mã JavaScript của trang: GET/POST, đường dẫn, tên trường gửi kèm và số dòng để tra lại."""
    found = {}
    for m in re.finditer(r'(\bapi\(\s*)?(?:`(/api/[^`]*)`|"(/api/[^"]*)")\s*(?:,\s*([^()]*)\))?', source):
        path = re.sub(r"\$\{(?:[^{}]|\{[^{}]*\})*\}", "<mã>", m[2] or m[3])
        kind, sent = "GET", ""
        if m[1] and m[4] is not None:
            kind, sent = "POST", m[4].strip()
            if re.fullmatch(r"\w+", sent):       # biến lấy từ hộp thoại: tìm tên các ô nhập khai báo ngay trước đó
                near = source[max(0, m.start() - 1500):m.start()]
                near = near[max(near.rfind("dialog("), near.rfind("const specs"), 0):]
                names = re.findall(r'name: "(\w+)", label: "([^"]+)"', near)
                sent = "{" + ", ".join(f"{n}: {label}" for n, label in names) + "}" if names else "{? tên trường: đọc mã nguồn quanh dòng này}"
        found.setdefault(f"{kind} {path} {sent}".strip(), source.count("\n", 0, m.start()) + 1)
    params = sorted(set(re.findall(r'params\.set\("(\w+)"', source)))
    filters = []
    for m in re.finditer(r"filterInputs: (\[.*?\])(?:\.filter\(Boolean\))? \}", source, re.S):
        path = re.findall(r'"(/api/[^"]*)"', source[:m.start()])[-1:]
        names = [f"{name}={label}{' (YYYY-MM-DD)' if date else ''}" for label, name, date in re.findall(r'\["([^"]+)", "(\w+)"(, "date")?', m[1])]
        filters += [f"bộ lọc của {p}: {', '.join(names)}" for p in path if names]
    return [f"{call}  (dòng {n})" for call, n in found.items()] + ([f"tham số của API danh sách: {', '.join(params)}"] if params else []) + filters


def show_json(value):
    """In gọn: mỗi phần tử của danh sách một dòng."""
    dump = lambda v: json.dumps(v, ensure_ascii=False)
    lists = {k: v for k, v in value.items() if isinstance(v, list) and v and isinstance(v[0], dict)} if isinstance(value, dict) else {"": value} if isinstance(value, list) else {}
    if isinstance(value, dict):
        print(dump({k: v for k, v in value.items() if k not in lists}))
    elif not lists:
        print(dump(value))
    for key, items in lists.items():
        print(f"{key} ({len(items)}):", *map(dump, items), sep="\n")


def fetch(url, data=None, post=False):
    reply, full, body = request(url, data, post)
    kind = reply.headers.get_content_type()
    print(f"=== {'POST' if post else 'GET'} {url} -> HTTP {reply.status} {'' if reply.url == full else reply.url}")
    if kind == "application/json" and not reply.headers.get_filename():
        show_json(value := json.loads(body))
        warn_more(url, full, post, data=value)
        no_effect(full, post or reply.status != 200, body)
        return
    if kind == "text/html":
        page = parse(body)
        print(page.text() + WRONG_FIELD * (post and reply.status >= 400))
        warn_more(url, full, post, page.links)
        no_effect(full, post or reply.status != 200, body)
        if reply.status == 200 and page.scripts and "[FORM" not in page.text() and not page.patterns and len(page.text()) < 300:
            for src in page.scripts:
                source = request(urllib.parse.urljoin(full, src))[2]
                path = save(src.split("?")[0], source)
                calls = api_list(source.decode("utf-8", "replace"))
                print(f"Trang này dựng bằng JavaScript, hãy gọi thẳng API JSON. Mã nguồn đã lưu {path}; các API trong đó:", *calls, sep="\n")
                for call in calls:
                    if me := re.match(r"GET (\S+/me)\b", call):
                        fetch(me[1])
        return
    path = save(reply.headers.get_filename() or urllib.parse.unquote(re.split(r"[/=]", full.rstrip("/"))[-1]) or "tep", body)
    print(f"({kind}, {len(body)} byte) đã lưu {path}")
    if kind.startswith("text/") or kind.endswith(("xml", "json")):
        print(body.decode("utf-8", "replace")[:8000])
    else:
        print("đọc bằng lệnh doc hoặc công cụ view")


def main():
    args = sys.argv[1:]
    post = args[:1] == ["POST"]
    args = args[post:]
    is_url = lambda a: a.startswith(("/", "http://", "https://"))
    urls = [a for a in args if is_url(a)]
    fields = [pair for a in args if not is_url(a) and "=" in a      # model đôi khi viết liền 'm=hang-hoa&id=SP1'
              for pair in (urllib.parse.parse_qsl(a, True) if re.fullmatch(r"\w+=[\w.-]*(&\w+=[\w.-]*)+", a) else [tuple(a.split("=", 1))])]
    # model hay viết "noi_dung=Kính gửi,\n..." trong nháy kép: shell giữ nguyên \n, thư gửi đi lộ hai ký tự đó. Đường dẫn Windows (D:\nhap) thì không đổi
    fields = [(name, value if re.search(r"[A-Za-z]:\\|\\\\\w", value) else value.replace("\\n", "\n")) for name, value in fields]
    raw = [a for a in args if a.startswith("{")]
    if raw and len(args) == 2:
        fields = json.loads(raw[0])
    elif not urls or ((fields or post) and len(urls) > 1) or any(not is_url(a) and "=" not in a for a in args):
        sys.exit(__doc__)
    for url in urls:
        fetch(url, fields, post or bool(fields))


if __name__ == "__main__":
    signal.signal(signal.SIGPIPE, signal.SIG_DFL)      # `web ... | head` không in lỗi
    main()
