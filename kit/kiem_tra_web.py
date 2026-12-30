"""Tự kiểm phần đọc trang của lệnh web: python kiem_tra_web.py [thư mục chứa harness/, mặc định bai_nop]"""
import contextlib
import email.message
import io
import pathlib
import re
import sys
import tempfile
import types
import urllib.parse
sys.path.insert(0, (sys.argv[1] if sys.argv[1:] else "bai_nop") + "/harness/container")
import web
from web import Page, api_list, warn_more

page = Page()
page.feed("""<title>Đơn</title><nav><a href='/a'>Đơn bán</a><a href='/b'>Kho</a></nav><p>Hạng: Nội bộ · Kênh: Sàn TMĐT</p>
<dl><dt>Ngày giao</dt><dd>05.08.2025</dd></dl>
<table><tr><th>Mã</th><th>Ghi chú</th></tr><tr><td><a href='/xem?ma=DH-0001'>DH-0001</a></td><td></td></tr></table>
<table><tr><th>Số</th></tr><tr><td>7</td></tr></table>1<a href='/a?trang=2'>2</a>""")
assert page.fields() == {"Hạng": "Nội bộ", "Kênh": "Sàn TMĐT", "Ngày giao": "05.08.2025"}, page.fields()
assert page.rows() == [[{"Mã": "DH-0001", "Ghi chú": ""}], [{"Số": "7"}]], page.rows()
assert "Đơn bán[/a] Kho[/b]" in page.text() and page.text().endswith("1 2") and "web '/a?trang=<mã>'" in page.text(), page.text()
page = Page()
page.feed("<a href='/files/DH%20201.pdf'>DH 201.pdf</a>")
assert "web '/files/<tên tệp>'" in page.text(), page.text()

source = '''list("/api/v1/x", cols);
dialog("Lập", [{ name: "sku", label: "Mã hàng" }], "Lưu", (v) => api(`/api/v1/x/${encodeURIComponent(id)}/y`, v));
api(`/api/v1/x/${enc}/close`, {}); api("/api/v1/me"); api("/api/v1/z", { a: v.a, lines });'''
assert [c.rsplit("  (", 1)[0] for c in api_list(source)] == [
    "GET /api/v1/x", "POST /api/v1/x/<mã>/y {sku: Mã hàng}", "POST /api/v1/x/<mã>/close {}", "GET /api/v1/me", "POST /api/v1/z { a: v.a, lines }"], api_list(source)


def warned(url, post=False, **what):
    with contextlib.redirect_stderr(io.StringIO()) as said:
        warn_more(url, "http://x.local:8080" + url, post, **what)
    return said.getvalue()


# Danh sách còn trang sau mà địa chỉ chưa nêu số trang thì phải báo
links = ["/kho", "/kho?ma=7", "/kho?loai=nhap&trang=2"]
assert "trang=2" in warned("/kho?loai=nhap", links=links) and "offset=25" in warned("/api/kho", data={"items": [1] * 25, "total": 60, "nextOffset": 25})
assert not (warned("/kho?trang=1", links=links) or warned("/don", links=links) or warned("/kho", True, links=links) or warned("/kho", links=links[:2])
            or warned("/api/kho", data={"items": [1] * 25, "total": 25, "nextOffset": None}) or warned("/api/kho?offset=25", data={"items": [1] * 25, "total": 60})
            or warned("/api/don/1", data={"id": 1, "total": 250000, "lines": []}))


# Tên trường chỉ lệch chữ hoa, gạch dưới thì sửa theo form đã xem; tên lạ hẳn thì giữ nguyên để phần mềm tự báo
with tempfile.TemporaryDirectory() as folder:
    web.SEEN = pathlib.Path(folder) / "ten"
    assert web.fix_names({"SKU": "A"}) == [("SKU", "A")]
    form = b"<form method=post><input name='sku'><input type=text name=\"tieu_de\"><select name=MOI[MA]></select></form>"
    web.urllib.request.urlopen = lambda *a, **k: types.SimpleNamespace(status=200, headers=email.message.EmailMessage(), read=lambda: form)
    web.request("http://x.local/don")
    with contextlib.redirect_stderr(io.StringIO()) as said:
        assert web.fix_names([("SKU", "A"), ("tieude", "x"), ("sku", "B"), ("MA", "1"), ("moi[ma]", "2")]) == [("sku", "A"), ("tieu_de", "x"), ("sku", "B"), ("MA", "1"), ("MOI[MA]", "2")]
    assert "SKU đã sửa thành sku" in said.getvalue(), said.getvalue()


def app(url, data=None, post=False):
    """Phần mềm giả: 5 phiếu, 2 phiếu một trang, chỉ hiểu tu=dd.mm.yyyy và loai=Nhập, lặng lẽ bỏ qua thứ khác, trang vượt quá thì trả trang cuối."""
    q = dict(urllib.parse.parse_qsl(url.partition("?")[2]))
    rows = [n for n in range(1, 6) if q.get("loai", "Nhập") == "Nhập" and (not re.fullmatch(r"\d\d\.\d\d\.\d{4}", q.get("tu", "")) or n >= int(q["tu"][:2]))]
    n = min(int(q.get("trang", 1)), max((len(rows) + 1) // 2, 1))
    keep = "".join(f"&{k}={v}" for k, v in q.items() if k != "trang")
    if "id" in q:
        return types.SimpleNamespace(status=200, headers=email.message.EmailMessage()), "http://x.local" + url, f"<title>Phiếu {q['id']} - Kho</title><p>Ghi chú: rỗng</p>".encode()
    html = ("<a href='/kho?muc=phieu'>Phiếu</a><form action='/kho'>" + "".join(f"<input type=hidden name={k} value='{v}'>" for k, v in q.items() if k != "tu")
            + f"Từ <input name=tu value='{q.get('tu', '')}' placeholder='dd.mm.yyyy'></form>" + ("<table><tr><th>Số</th></tr>" + "".join(f"<tr><td>{x}</td></tr>" for x in rows[2 * n - 2:2 * n]) + "</table>"
            + "".join(f"<a href='/kho?{keep}&trang={p}'>{p}</a>" for p in range(1, (len(rows) + 1) // 2 + 1) if p != n) if rows else "Không có dòng nào."))
    return types.SimpleNamespace(status=200, headers=email.message.EmailMessage()), "http://x.local" + url, html.encode()


def opened(url):
    web.CHECKED.clear()
    with contextlib.redirect_stderr(io.StringIO()) as said:
        got = web.trang(url)
    return got, "\n".join(line for line in said.getvalue().splitlines() if "chia nhiều trang" not in line)


web.request = app
assert "tu=\"\"(text, mẫu dd.mm.yyyy)" in opened("/kho")[0]["chu"]
for url, words in {"/kho?tu=03/12/2026": "tu=03/12/2026 không có tác dụng", "/kho?khoa=1": "khoa=1 không có tác dụng", "/kho?loai=PN": "loai=PN làm danh sách rỗng",
                   "/kho?page=2": "page=2 không có tác dụng", "/kho?trang=4": "trang=4 không có tác dụng"}.items():
    assert words in opened(url)[1], (url, opened(url)[1])
for url in ("/kho", "/kho?tu=03.12.2026", "/kho?muc=phieu", "/kho?trang=1", "/kho?trang=2", "/kho?trang=3", "/kho?tu=03.12.2026&trang=2", "/kho?id=PN-1"):
    assert not opened(url)[1], (url, opened(url)[1])
got, p = [], 1
while rows := [r for t in opened(f"/kho?trang={p}")[0]["bang"] for r in t]:      # vòng lặp "đọc tới khi hết dòng" phải dừng, không cộng trùng trang cuối
    got, p = got + rows, p + 1
assert [r["Số"] for r in got] == ["1", "2", "3", "4", "5"], got
js = '''list("/api/v1/docs", [["Ngày", "date"]], { filterInputs: [["Kho", "warehouse"], a ? ["Mã", "sku"] : null,
  ["Từ ngày", "from", "date"]].filter(Boolean) }));'''
assert "bộ lọc của /api/v1/docs: warehouse=Kho, sku=Mã, from=Từ ngày (YYYY-MM-DD)" in api_list(js), api_list(js)


# gui(): bị từ chối thì nêu lý do bằng chữ và nhắc tên trường; gửi được thì luôn in một dòng xác nhận dù model quên print
def reply_with(status, text, kind="text/html"):
    headers = email.message.EmailMessage()
    headers["Content-Type"] = kind
    return lambda *a: (types.SimpleNamespace(status=status, headers=headers), "http://x.local/erp", text.encode())


web.request = reply_with(400, "<title>Không lưu được</title><style>p{}</style><p>Không có thay đổi nào để lưu.</p>")
try:
    web.gui("/erp", {"MA": 1})
    raise SystemExit("gui() phải ném lỗi khi HTTP 400")
except RuntimeError as e:
    assert "Không có thay đổi nào để lưu." in str(e) and "<" not in str(e) and "[FORM" in str(e), e
web.request = reply_with(200, "<title>Đã lưu</title>")
with contextlib.redirect_stderr(io.StringIO()) as said:
    web.gui("/erp", {"MOI[MA]": 1})
    web.request = reply_with(200, "null", "application/json")
    web.gui("/api/x")
assert "đã gửi /erp: # Đã lưu" in said.getvalue() and "đã gửi /api/x: null" in said.getvalue(), said.getvalue()

sent = []
web.fetch, sys.argv = lambda *a: sent.append(a), ["web", "/erp", "m=hang-hoa&id=SP1", "GN[SP1]=95000", "ten=A & B"]
web.main()
assert sent == [("/erp", [("m", "hang-hoa"), ("id", "SP1"), ("GN[SP1]", "95000"), ("ten", "A & B")], True)], sent
# \n viết trong nháy kép của shell thành xuống dòng thật, đường dẫn Windows thì giữ nguyên
sys.argv = ["web", "/thu", r"body=Kính gửi,\n\nTổng cộng: 5 đ", r"tep=D:\nhap\moi.txt", r"may=\\kho\nhap"]
web.main()
assert sent[1][1] == [("body", "Kính gửi,\n\nTổng cộng: 5 đ"), ("tep", r"D:\nhap\moi.txt"), ("may", r"\\kho\nhap")], sent[1]
print("ok")
