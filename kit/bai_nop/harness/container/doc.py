"""doc: in nội dung tài liệu ra văn bản. Dùng: doc tệp [tệp ...]
Đọc pdf, docx, xlsx và tệp văn bản. ~~chữ~~ là chữ bị gạch ngang trong tệp docx, xlsx."""
import re
import signal
import subprocess
import sys
from pathlib import Path


def run(*cmd):
    return subprocess.run(cmd, capture_output=True, text=True, errors="replace").stdout


def pdf(path):
    text = run("pdftotext", "-layout", str(path), "-")
    pages = text.split("\f")[:-1] or [text]
    if not text.strip():
        print(f"({len(pages)} trang ảnh, không có chữ: đưa thẳng tệp PDF này vào view)")
        return
    pictures = len(run("pdfimages", "-list", str(path)).splitlines()[2:])
    for number, page in enumerate(pages, 1):
        page = re.sub(r"\n\s*\n+", "\n", re.sub(r" {4,}", "   ", page)).strip()
        print(f"[trang {number}/{len(pages)}]\n{page or '(trang ảnh, không có chữ: đưa thẳng tệp PDF này vào view)'}")
    if pictures:
        print(f"(PDF có {pictures} ảnh nhúng, chữ trong ảnh không in ở trên: đưa thẳng tệp PDF này vào view)")


def docx(path):
    import docx as lib
    from docx.table import Table

    def line(p):
        return "".join(f"~~{r.text}~~" if r.font.strike or r.font.double_strike else r.text for r in p.runs) or p.text

    d = lib.Document(path)
    for section in d.sections:
        for part in (section.header, section.footer):
            for p in part.paragraphs:
                if p.text.strip():
                    print("[đầu/chân trang]", line(p))
    for block in d.iter_inner_content():
        if isinstance(block, Table):
            for row in block.rows:
                print(" | ".join(" ".join(line(p) for p in cell.paragraphs) for cell in row.cells))
        elif block.text.strip():
            print(line(block))
    if d.inline_shapes:
        print(f"(có {len(d.inline_shapes)} ảnh nhúng: unzip tệp docx rồi view word/media/*)")


def xlsx(path):
    import openpyxl
    book, values = openpyxl.load_workbook(path), openpyxl.load_workbook(path, data_only=True)
    for sheet in book.worksheets:
        print(f"[sheet {sheet.title!r} {sheet.dimensions}{'' if sheet.sheet_state == 'visible' else ' ẨN'}] "
              "(số để trần, chữ trông như số hay ngày để trong nháy)")
        for index, row in enumerate(sheet.iter_rows()):
            if index >= 250:
                print(f"... còn {sheet.max_row - 250} dòng, đọc tiếp bằng openpyxl")
                break
            cells = []
            for cell in row:
                value = cell.value
                if value is None:
                    continue
                if hasattr(value, "strftime"):
                    text = value.isoformat(" ").removesuffix(" 00:00:00") if hasattr(value, "date") else str(value)
                elif isinstance(value, str) and value.startswith("="):
                    text = f"{value} -> {values[sheet.title][cell.coordinate].value}"
                elif isinstance(value, str):
                    text = repr(value) if re.fullmatch(r"[\s\d.,/:đ%-]+", value) or value != value.strip() or "\n" in value else value
                else:
                    text = str(value)
                if cell.font and cell.font.strike:
                    text = f"~~{text}~~"
                if cell.comment:
                    text += f" {{ghi chú ô: {cell.comment.text}}}"
                cells.append(f"{cell.column_letter}={text}")
            if cells:
                hidden = " (dòng ẨN)" if sheet.row_dimensions[row[0].row].hidden else ""
                print(f"{row[0].row}{hidden}: " + " | ".join(cells))
        if sheet.merged_cells.ranges:
            print(f"(ô gộp: {', '.join(map(str, sheet.merged_cells.ranges))})")
        if columns := [k for k, c in sheet.column_dimensions.items() if c.hidden]:
            print(f"(cột ẨN: {', '.join(columns)})")


def main():
    if not sys.argv[1:]:
        sys.exit(__doc__)
    for name in sys.argv[1:]:
        path = Path(name)
        print(f"=== {path}")
        try:
            path.stat()     # tệp không có thì báo lỗi ngay, pdftotext lại lặng lẽ trả về rỗng
            kind = path.suffix.lower()
            if kind in (".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp", ".tif", ".tiff"):
                print("(tệp ảnh: dùng công cụ view)")
            elif kind == ".pdf":
                pdf(path)
            elif kind == ".docx":
                docx(path)
            elif kind in (".xlsx", ".xlsm"):
                xlsx(path)
            else:
                data = path.read_bytes()
                try:
                    print(data.decode("utf-8-sig"))
                except UnicodeDecodeError:
                    print(f"(không phải UTF-8, {len(data)} byte, 300 byte đầu: {data[:300]!r}; tệp doc, xls, odt, ods, rtf thì đổi trước: "
                          "libreoffice --headless --convert-to pdf --outdir /tmp/doi TỆP, rồi doc hoặc view tệp pdf đó)")
        except Exception as e:
            print(f"(không đọc được: {type(e).__name__}: {e})")


if __name__ == "__main__":
    signal.signal(signal.SIGPIPE, signal.SIG_DFL)      # `web ... | head` không in lỗi
    main()
