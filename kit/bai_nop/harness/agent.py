"""Harness Track 2: vòng lặp gọi công cụ giữa model VNPT AI và container của task.

Model có ba công cụ: shell, view (xem ảnh, trang PDF) và, với task GUI, screen (thao tác màn hình rồi nhận ảnh chụp).
"""
import asyncio
import json
import os
import re
import shlex
import time
import unicodedata
from datetime import datetime, timezone
from itertools import groupby
from pathlib import Path

import openai
from harbor.agents.base import AgentCapabilities, BaseAgent
from harbor.agents.terminus_2.terminus_2 import Terminus2

from .prompts import ACCENTS, CHECK, COPY_ALL, GUI, INVENTED, READ_PAGES, REVIEW, SENT, SYSTEM, WEB
from .screen import NOT_VIA_SCREEN, SCREEN_TOOL, SIZE, box, script

TASK_SECONDS = 600          # [agent].timeout_sec của mọi task
MAX_STEPS = 90
OUTPUT_CHARS = 10_000       # một kết quả lệnh dài hơn thì lưu ra tệp, chỉ đưa model phần đầu và cuối
EXCERPT_CHARS = 6_000
SHRINK_TOKENS = 34_000      # quá mức này thì lược kết quả cũ; đã thử 24.000: tiết kiệm token hơn nhưng v-pro quên địa chỉ thư, phải đọc lại tệp
KEEP_MESSAGES = 10
MAX_IMAGES = 6
READER = "v-flash"
MAX_PAGES = 120             # số trang đọc hàng loạt trong một lần gọi view kèm question
FEW = 3                     # từ ngần này ảnh trở xuống thì kèm ảnh gốc cho model chính tự nhìn: nó hầu như luôn kèm question, kể cả với một phiếu viết tay
# Mã tự gửi POST, không qua lệnh web (lệnh web tự chặn khi chưa rà soát)
WRITES = re.compile(r"""["'](POST|PUT|PATCH|DELETE)["']|-X\s*(POST|PUT|PATCH|DELETE)|requests\.(post|put|patch|delete)\(|Request\([^\n]*\bdata\s*=|curl[^\n|]*\s(-d|-F|--data\S*|--form|--json)[\s=]""")
SENDS = re.compile(r"\bweb\s+(POST\s+)?\S+\s+\S*=|\bgui\(")
# Tiếng thường gặp viết không dấu; không tính chữ trong đường dẫn và tên trường (nhap-kho, tong_tien)
BARE = re.compile(r"(?<![\w/-])(khong|cua|duoc|khach|tong|cong|chao|xin|theo|kinh|gui|xac|nhan|thanh|tien|ngay|thang|phong|phieu|giao|nhap|xuat|yeu|cau|nhung|trong|voi|luong|hoa|quy|nghi|viec|nguoi|hang|gia"
                  r"|don|bao|dieu|chinh|kiem|cuoi|bien|kho|phan|sau|khi|tru|luc|tra|loi|dich|vu|chung|toi|dinh|thue|muc|dat|mua|ban|nha|cung|cap|nop|chuyen|khoan|vuot|han|thieu|thua|lech|lap|lai|huy)(?![\w/-])")
MAIL = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
ZOOM_OUT = [{"type": "key", "keys": "ctrl+-"}] * 2        # trình duyệt còn 80%: thấy nhiều hơn trong một ảnh; ở 75% v-pro đọc sai email 4/15 lần, ở 80% là 0/15

# Phần suy nghĩ không gửi lại được cho bước sau (gửi lại thì v-pro vẫn tính lại từ đầu), nên bắt ghi điều đã chốt vào tham số của lệnh
NOTES = {"type": "string", "description": "Ghi TRƯỚC khi viết lệnh: những điều vừa chốt mà bước sau còn dùng, đủ con số, mã, địa chỉ email: số liệu đã đọc, kết quả đã tính cho từng đối tượng, quyết định kèm căn cứ, thư sẽ phải trả lời (mã thư, địa chỉ, tiêu đề), cách hiểu đã chọn cho chỗ đề mơ hồ, việc đã làm xong. Suy nghĩ và kết quả cũ bị xóa, chỉ ghi chú này còn lại. Không có gì mới thì để rỗng."}
SHELL_TOOL = {"type": "function", "function": {
    "name": "shell", "description": "Chạy lệnh bash trong máy làm việc (quyền root, thư mục /app). Trả về stdout và stderr.",
    "parameters": {"type": "object", "properties": {"notes": NOTES, "command": {"type": "string"}}, "required": ["notes", "command"]}}}
VIEW_TOOL = {"type": "function", "function": {
    "name": "view", "description": "Xem bằng mắt ảnh hoặc trang PDF. Ảnh chỉ giữ được vài bước: xem xong hãy ghi ngay dữ liệu đọc được vào câu trả lời.",
    "parameters": {"type": "object", "properties": {
        "files": {"type": "array", "items": {"type": "string"},
                  "description": f"Đường dẫn, tối đa {MAX_IMAGES} ảnh mỗi lần (có question thì {MAX_PAGES}). PDF: 'a.pdf' là mọi trang, 'a.pdf#2' là trang 2. Dùng được mẫu như /tmp/tai_ve/*.pdf."},
        "question": {"type": "string", "description": "Tùy chọn, bắt buộc khi có nhiều hơn 6 ảnh: ghi rõ cần chép gì từ mỗi ảnh. Công cụ đọc từng trang và trả về chữ thay vì ảnh."},
        "crop": {"type": "string", "description": "Tùy chọn, phóng to một vùng: 'x0,y0,x1,y1' theo thang 0-1000 của ảnh."}},
        "required": ["files"]}}}


class EmptyReply(openai.APIError):
    """Gateway trả 200 nhưng không có câu trả lời: xử lý như lỗi gateway."""
    def __init__(self):
        Exception.__init__(self, "phản hồi rỗng")


def cut(text: str, limit: int = OUTPUT_CHARS) -> str:
    if len(text) <= limit:
        return text
    return f"{text[:limit * 2 // 3]}\n...[bỏ {len(text) - limit} ký tự ở giữa]...\n{text[-limit // 3:]}"


def clean(text: str) -> str:
    """Thay surrogate lẻ model đôi khi sinh ra: không mã hóa được UTF-8 nên làm hỏng mọi lượt gọi sau đó."""
    return text.encode("utf-8", "replace").decode("utf-8")


def picture(data: str, mime: str = "image/jpeg") -> dict:
    return {"type": "image_url", "image_url": {"url": f"data:{mime};base64,{''.join(data.split())}"}}


def groups(pages: list[tuple]) -> list[list[tuple]]:
    """Chia các (tệp, trang) thành từng lượt đọc. Trang của tệp nhiều trang không đọc chung với tệp khác: đo trên 75 trang, đọc chung thì V Flash
    gán chữ của tệp này cho tệp kia ở 8 trang, đọc riêng thì không sai trang nào. Tệp một trang thì gộp 4 tệp một lượt cho kịp giờ."""
    found = []
    for _, same in groupby(pages, key=lambda item: item[0]):
        same = list(same)
        if len(same) == 1 and found and len(found[-1]) < 4 and len({path for path, _ in found[-1]}) == len(found[-1]):
            found[-1] += same
        else:
            found += [same[i:i + MAX_IMAGES] for i in range(0, len(same), MAX_IMAGES)]
    return found


def unaccented(command: str) -> bool:
    """Lệnh gửi dữ liệu có chuỗi tiếng Việt viết không dấu: V Pro hay viết vậy khi vội, thư sai mẫu câu bắt buộc thì mất cả bài."""
    return bool(SENDS.search(command) or WRITES.search(command)) and any(
        len(set(BARE.findall(text.lower()))) > 3 and not any(map(unicodedata.combining, unicodedata.normalize("NFD", text)))
        for text in re.findall(r""""(?:[^"\\]|\\.)*"|'(?:[^'\\]|\\.)*'""", command))


class HarnessAgent(BaseAgent):
    # Thiếu hai dòng này Harbor báo "does not support inference connection overrides"
    MODEL_CONNECTION = Terminus2.MODEL_CONNECTION
    capabilities = AgentCapabilities(base_url=True)

    def __init__(self, *args, main: str = "v-pro", effort: str = "medium", seconds: int = TASK_SECONDS, **kwargs):
        super().__init__(*args, **kwargs)
        self.main, self.effort = main, effort
        self.warn_at, self.stop_at = seconds - 170, seconds - 30

    @staticmethod
    def name() -> str:
        return "harness"

    def version(self) -> str:
        return "0.2.0"

    async def setup(self, environment) -> None:
        for _ in range(2):      # thiếu công cụ thì model vẫn còn shell, nên lỗi ở đây không được làm hỏng cả task
            try:
                await environment.upload_dir(Path(__file__).parent / "container", "/opt/harness")
                done = await environment.exec(
                    "mkdir -p /app/output; for t in web doc img; do printf '#!/bin/sh\\nexec python3 /opt/harness/%s.py \"$@\"\\n' $t > /usr/local/bin/$t; "
                    "chmod +x /usr/local/bin/$t; done; "
                    "python3 -m pip install -q --no-index --no-deps --no-compile --root-user-action=ignore /opt/harness/wheels/*.whl", timeout_sec=90)
                if not done.return_code:
                    return
                error = done.stderr or done.stdout
            except Exception as e:
                error = e
            self.logger.warning("cài công cụ lỗi: %s", error)

    # ---- môi trường task

    async def sh(self, command: str, timeout: int = 100) -> str:
        try:
            done = await self.env.exec(command, cwd="/app", env=self.shell_env, timeout_sec=timeout)
        except Exception as e:      # quá giờ hay docker lỗi: để model tự đổi cách làm, không làm hỏng cả lượt
            return f"(lệnh không hoàn thành: {type(e).__name__}: {str(e)[:300]})"
        text = "\n".join(part.strip("\n") for part in (done.stdout, done.stderr) if part and part.strip())
        return (text or "(không có đầu ra)") + (f"\n(mã thoát {done.return_code})" if done.return_code else "")

    async def shell(self, command: str) -> str:
        return await self.shorten(await self.sh(command), OUTPUT_CHARS, EXCERPT_CHARS)

    async def shorten(self, text: str, limit: int, excerpt: int) -> str:
        if len(text) <= limit:
            return text
        self.saved += 1
        local = self.logs_dir / f"out_{self.saved}.txt"
        local.write_text(text, encoding="utf-8", newline="\n")
        try:
            await self.env.upload_file(local, f"/tmp/{local.name}")
        except Exception as e:
            self.logger.warning("không lưu được kết quả dài: %s", e)
            return cut(text)
        return f"(kết quả dài {len(text)} ký tự, {text.count(chr(10)) + 1} dòng; bản đầy đủ ở /tmp/{local.name}, xử lý tiếp bằng python hoặc sed)\n{cut(text, excerpt)}"

    def unseen(self, command: str) -> set[str]:
        """Địa chỉ email trong lệnh gửi mà chưa hiện ra ở đâu: V Pro quên địa chỉ thật thì đoán theo tên khách. Mỗi địa chỉ chỉ chặn một lần, vì có thể nó nằm trong ảnh."""
        found = set(MAIL.findall(command.lower())) - self.mails if SENDS.search(command) or WRITES.search(command) else set()
        self.mails |= found
        return found

    async def allow_writes(self) -> None:
        self.reviewed = True
        await self.sh("touch /tmp/.da_ra_soat")

    async def view(self, files: list[str], crop="", question="") -> list[dict] | str:
        wanted = []
        for name in files:
            if "*" in name:
                files.extend((await self.sh(f"ls -d {name.replace(' ', '?')} | grep -v '[*]'")).splitlines()[:MAX_PAGES])
                continue
            path, _, page = name.partition("#")
            pages = re.findall(r"\d+", page)[:1]
            if path.lower().endswith(".pdf") and not pages:
                found = re.search(r"Pages:\s+(\d+)", await self.sh(f"pdfinfo {shlex.quote(path)}"))
                pages = [str(n + 1) for n in range(int(found[1]) if found else 1)]
            wanted += [(path, page) for page in pages or ["1"]]

        async def load(path: str, page: str) -> list[dict]:
            data = await self.sh(f"img {shlex.quote(path)} {page} {shlex.quote(box(crop))}")
            label = f"{path}#{page}" if path.lower().endswith(".pdf") else path
            if re.fullmatch(r"[A-Za-z0-9+/=\s]{200,}", data):
                return [{"type": "text", "text": label}, picture(data)]
            return [{"type": "text", "text": f"{label}: {data[-300:]}"}]

        if question:
            gate, originals = asyncio.Semaphore(3), {}

            async def read(group: list[tuple]) -> str:
                async with gate:
                    pages, names = [], []
                    for number, item in enumerate(group, 1):
                        label, *image = originals[item] = await load(*item)
                        names.append(label["text"])
                        pages += [{"type": "text", "text": f"Ảnh {number}:" if image else f"Ảnh {number}: (không mở được)"}, *image]
                    reply = await self.ask([{"role": "user", "content": [{"type": "text", "text": READ_PAGES.format(count=len(group), question=question)}, *pages]}], [], reader=True)
                    self.used[0] += reply.usage.prompt_tokens
                    self.used[1] += reply.usage.completion_tokens
                    text = reply.choices[0].message.content or ""
                    self.reads.append({"response_id": reply.id, "model_name": reply.model, "images": names, "content": text})
                if reply.choices[0].finish_reason == "length":      # chép quá dài hoặc lặp chữ tới khi bị cắt
                    half = len(group) // 2
                    if half:
                        return "\n".join([await read(group[:half]), await read(group[half:])])
                    text = cut(text, EXCERPT_CHARS) + "\n(bản chép bị cắt vì quá dài: xem thẳng trang này, không kèm question)"
                # model hay lấy tiêu đề trong ảnh làm nhãn, nên cho nó trả lời theo số rồi gắn lại tên tệp ở đây
                return re.sub(r"^\W*(?:Ảnh )?(\d+)\W*=>", lambda m: names[int(m[1]) - 1] + " =>" if 0 < int(m[1]) <= len(names) else m[0], text, flags=re.M)
            texts = await asyncio.gather(*map(read, groups(wanted[:MAX_PAGES])))
            left = f"\n(mới đọc {MAX_PAGES}/{len(wanted)} trang)" if len(wanted) > MAX_PAGES else ""
            text = await self.shorten("\n".join(texts) + left, 30_000, 20_000)
            return text if len(wanted) > FEW else [{"type": "text", "text": f"{text}\n\nẢnh gốc, tự nhìn để đối chiếu (bản chép có thể sai chữ viết tay, con số, dấu):"}, *(part for item in wanted for part in originals[item])]
        parts = [part for item in wanted[:MAX_IMAGES] for part in await load(*item)]
        if len(wanted) > MAX_IMAGES:
            parts.append({"type": "text", "text": f"(mới xem {MAX_IMAGES}/{len(wanted)}, còn: {', '.join(f'{p}#{n}' for p, n in wanted[MAX_IMAGES:])})"})
        return parts

    async def screen(self, actions: list[dict], zoom: str = "") -> list[dict]:
        if not actions or actions[-1]["type"] not in ("screenshot", "zoom"):
            actions = actions + [{"type": "screenshot", "zoom": zoom}]
        if self.near:       # ảnh nhỏ quanh chỗ bấm chỉ có ích ngay sau lần bấm đó
            del self.near[-2:]
        parts, self.near = [], None
        for block in re.split(r"^@@", await self.sh(script(self.gui, actions, MAX_IMAGES), 300), flags=re.M)[1:]:
            head, _, data = block.partition("\n")
            kind, number, rest = (head.split(" ", 2) + [""])[:3]
            if kind == "DUNG":
                parts.append({"type": "text", "text": f"(đủ {MAX_IMAGES} ảnh, các thao tác sau thao tác {number} CHƯA làm)"})
                continue
            if kind == "CUON":
                told = {"HET": "khung đã cuộn HẾT về phía đó, phần tận cùng đang hiện", "CON": "đã cuộn, phía đó CÒN phần chưa hiện"}
                parts.append({"type": "text", "text": f"(thao tác {number}: {told.get(rest.strip(), 'không cuộn được khung tại x, y về phía đó: khung không có phần bị che, hoặc x, y nằm ngoài khung')})"})
                continue
            if kind == "BAM":
                label = f"chỗ bấm ở thao tác {number}, chụp ngay TRƯỚC khi bấm, phóng to; dấu thập hồng là điểm bấm ({rest}), số ở mép là tọa độ màn hình. Dấu không nằm trong đúng ô, nút, dòng cần bấm là BẤM TRƯỢT: tính lại tọa độ theo thước rồi bấm lại:"
            elif kind == "LOI":
                label = f"thao tác {number} lỗi: {rest}. Từ thao tác {number} trở đi CHƯA làm. Màn hình lúc này:"
            else:
                label = f"màn hình sau thao tác {number}" + (f", PHÓNG TO vùng {rest}, số ở mép là tọa độ màn hình:" if rest else ":")
            good = re.fullmatch(r"[A-Za-z0-9+/=\s]{200,}", data)
            parts += [{"type": "text", "text": label if good else f"{label} không chụp được: {data[-300:]}"}] + ([picture(data)] if good else [])
            self.near = parts if good and kind == "BAM" else None
        return parts or [{"type": "text", "text": "không thao tác được trên màn hình, thử lại"}]

    async def call_tool(self, call) -> str | list[dict]:
        try:
            args = json.loads(call.function.arguments or "{}")
            match call.function.name:
                case "shell" if self.gui and NOT_VIA_SCREEN.search(args["command"]):
                    return "Bị chặn: phần mềm trong task này chỉ được xem và thao tác bằng công cụ screen; shell chỉ để đọc /app/files, tính toán, ghi tệp kết quả."
                case "shell" if self.site and not self.told and self.stop_at - self.elapsed() > 45 and unaccented(args["command"]):
                    self.told = True
                    return ACCENTS
                case "shell" if self.site and self.stop_at - self.elapsed() > 45 and (mails := self.unseen(args["command"])):
                    return INVENTED.format(mails=", ".join(sorted(mails)))
                case "shell" if self.site and not self.reviewed and WRITES.search(args["command"]):
                    self.review = True
                    return REVIEW
                case "shell":
                    text = await self.shell(args["command"])
                    if "@@CHUA_GUI" in text:
                        self.review = True
                        return f"{text}\n{REVIEW}"
                    return text
                case "view":
                    files = args["files"]
                    return await self.view([files] if isinstance(files, str) else files, args.get("crop") or "", args.get("question") or "")
                case "screen" if self.gui:
                    actions = args.get("actions") or []
                    if isinstance(actions, str):        # v-pro đôi khi gửi danh sách dưới dạng chuỗi, có thể kèm rác phía sau
                        actions = json.JSONDecoder().raw_decode(actions)[0]
                    return await self.screen([actions] if isinstance(actions, dict) else actions, args.get("zoom") or "")
            return f"không có công cụ {call.function.name}; web và doc là lệnh, chạy qua công cụ shell, ví dụ command: doc /app/files/a.pdf"
        except (ValueError, KeyError, TypeError, AttributeError) as e:
            return f"tham số sai ({type(e).__name__}: {e}); hãy gọi lại đúng khai báo công cụ"
        except openai.APIError as e:      # chỉ view kèm question gọi model
            return f"chưa đọc được ảnh ({type(e).__name__}), gọi lại với ít trang hơn"
        except Exception as e:      # harness dừng vì lỗi thì cả task 0 điểm
            self.logger.warning("công cụ lỗi", exc_info=True)
            return f"công cụ lỗi ({type(e).__name__}: {str(e)[:300]}); thử lại hoặc làm cách khác"

    # ---- model

    async def ask(self, messages: list[dict], tools: list[dict], effort: str = "", reader: bool = False):
        """Một lượt gọi model, chờ và gọi lại khi gateway lỗi; hết giờ thì ném lỗi cuối cùng.
        V Pro hết hạn mức phút thì lượt đó nhờ V Flash (hạn mức riêng), trừ task GUI (V Flash bấm trượt), lượt tự kiểm và
        từ lúc bắt đầu ghi dữ liệu lên phần mềm; hai trường hợp sau chỉ nhờ V Flash khi V Pro hỏng quá 90 giây. reader: đọc ảnh hàng loạt, dùng V Flash trước, không cần suy luận."""
        waits, begun, model = 0, time.monotonic(), READER if reader else self.main
        spare = self.main if reader else "v-flash" if self.main == "v-pro" and not (self.gui or effort == "xhigh" or self.reviewed) else self.main
        while True:
            left = self.stop_at - self.elapsed()
            think = {"reasoning_effort": effort or self.effort} if model == "v-pro" else {"extra_body": {"chat_template_kwargs": {"enable_thinking": effort != "low"}}}
            try:
                called = time.monotonic()
                reply = await self.client.chat.completions.create(
                    model=self.models[model], messages=messages, max_tokens=8192, temperature=0 if reader else 0.6, timeout=max(5, min(120, left)),
                    **({"tools": tools} if tools else {}), **(think if self.effort != "none" and not reader else {}))
                if not getattr(reply, "choices", None) or not reply.usage:
                    raise EmptyReply
                if model == self.main:
                    self.blocked = None
                self.timing = {"retries": waits, "waited": round(called - begun, 1), "model_seconds": round(time.monotonic() - called, 1)}
                return reply
            except openai.BadRequestError as e:
                error = e
                if len(messages) <= 4 or waits > 3:
                    raise
                self.logger.warning("yêu cầu bị từ chối, lược ngữ cảnh: %s", e)
                self.shrink(messages, keep=max(2, KEEP_MESSAGES - 3 * (waits + 1)))
                pause = 1
            except openai.APIError as e:        # 429, 5xx, quá giờ, mất kết nối
                error = e
                if model == self.main and self.blocked is None:
                    self.blocked = called
                gone = not self.gui and self.blocked is not None and time.monotonic() - self.blocked > 90       # lâu hơn hạn mức phút
                if gone:
                    spare = "v-flash"
                if gone or isinstance(e, openai.RateLimitError):
                    model, pause = (spare, 0) if model != spare else (self.main, 5)
                else:
                    self.logger.warning("gateway lỗi: %s", e)
                    pause = min(2 * 2 ** waits, 15)
            waits += 1
            if left <= pause + 5:
                raise error     # không ném TimeoutError: Harbor sẽ coi là hết giờ và không cho chạy lại
            await asyncio.sleep(pause)

    def elapsed(self) -> float:
        return time.monotonic() - self.started

    @staticmethod
    def drop_images(messages: list[dict], keep: int) -> None:
        """Giữ ảnh của tin nhắn mới nhất và các tin nhắn trước đó trong phạm vi `keep` ảnh, lược phần còn lại và mọi ảnh đã quá KEEP_MESSAGES tin nhắn."""
        total = 0
        for age, message in enumerate(reversed(messages)):
            count = isinstance(message.get("content"), list) and sum(p["type"] == "image_url" for p in message["content"])
            if count:
                if age >= KEEP_MESSAGES or total and total + count > keep:
                    message["content"] = "\n".join(p["text"] if p["type"] == "text" else "[ảnh cũ đã lược]" for p in message["content"])
                    count = keep
                total += count

    @staticmethod
    def shrink(messages: list[dict], keep: int = KEEP_MESSAGES) -> None:
        for message in messages[2:-keep]:
            if message["role"] == "tool" and isinstance(message["content"], str) and len(message["content"]) > 700:
                message["content"] = message["content"][:500] + "\n...[kết quả cũ đã lược, chạy lại lệnh nếu cần]"

    # ---- nhật ký

    def log(self, source: str, message: str, **extra) -> None:
        if self.reads:      # các lượt đọc ảnh hàng loạt từ bước trước tới giờ
            extra["extra"], self.reads = {**extra.get("extra", {}), "reader_calls": self.reads}, []
        self.steps.append({"step_id": len(self.steps) + 1, "timestamp": datetime.now(timezone.utc).isoformat(), "source": source,
                           "message": message, **extra})
        data = {"schema_version": "ATIF-v1.8", "session_id": self.session_id or "harness",
                "agent": {"name": self.name(), "version": self.version(), "model_name": self.models[self.main]}, "steps": self.steps,
                "final_metrics": {"total_prompt_tokens": self.used[0], "total_completion_tokens": self.used[1], "total_steps": len(self.steps)}}
        (self.logs_dir / "trajectory.json").write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8", errors="replace")

    def log_reply(self, reply, results: list[dict], timing: dict) -> None:
        message, usage = reply.choices[0].message, reply.usage
        extra = {"model_name": reply.model, "metrics": {"prompt_tokens": usage.prompt_tokens, "completion_tokens": usage.completion_tokens},
                 "extra": {"response_id": reply.id, "finish_reason": reply.choices[0].finish_reason, "elapsed": round(self.elapsed(), 1), **timing}}
        if reasoning := getattr(message, "reasoning_content", None):
            extra["reasoning_content"] = reasoning
        if message.tool_calls:
            extra["tool_calls"] = [{"tool_call_id": c.id, "function_name": c.function.name, "arguments": as_object(c.function.arguments)}
                                   for c in message.tool_calls]
            extra["observation"] = {"results": results}
        self.log("agent", message.content or "", **extra)

    # ---- vòng lặp chính

    async def run(self, instruction, environment, context) -> None:
        self.started, self.env, self.steps, self.used, self.saved, self.reads = time.monotonic(), environment, [], [0, 0], 0, []
        self.review = self.reviewed = self.told = False     # đã chặn lần ghi đầu tiên; đã cho phép ghi; đã nhắc viết đủ dấu
        self.blocked = None     # lúc mô hình chính bắt đầu hỏng liên tục
        self.mails = set()      # địa chỉ email đã hiện ra trong đề và kết quả công cụ
        self.near = None        # kết quả screen gần nhất nếu có kèm ảnh nhỏ quanh chỗ bấm (hai phần cuối)
        self.models = {name.split("/")[-1]: name for name in map(str.strip, os.environ["VNPTAI_MODELS"].split(","))}
        self.client = openai.AsyncOpenAI(base_url=self.model_connection.resolved_base_url, api_key=self.model_connection.api_key,
                                         max_retries=0)
        try:
            async with asyncio.timeout(self.stop_at + 20):      # lệnh đang chạy dở không được kéo quá giờ của task
                await self.work(instruction)
        except Exception as e:
            # Chưa gọi được model lần nào thì để lỗi nổi lên cho Harbor chạy lại; đã làm dở thì giữ kết quả hiện có.
            if not self.used[0]:
                raise
            self.logger.warning("dừng sớm: %s: %s", type(e).__name__, e, exc_info=not isinstance(e, openai.APIError))
        finally:
            context.n_input_tokens, context.n_output_tokens = self.used
            await self.client.close()

    async def work(self, instruction: str) -> None:
        self.gui = "http" if "gui.local" in instruction else "x11" if "DISPLAY=:99" in instruction else None
        if self.gui and (size := re.search(r"\b(\d{3,4})x(\d{3,4})\b", instruction)):
            SIZE[self.gui] = int(size[1]), int(size[2])
        self.site = site = None if self.gui else re.search(r"https?://[\w.-]+(?::\d+)?(/[\w/-]*)?", instruction)
        self.shell_env = {"PYTHONIOENCODING": "utf-8", "LC_ALL": "C.UTF-8", **({"WEB_BASE": site[0], "PYTHONPATH": "/opt/harness", "PYTHONDONTWRITEBYTECODE": "1"} if site else {}),
                          **({"DISPLAY": ":99"} if self.gui == "x11" else {})}
        tools = [SHELL_TOOL, VIEW_TOOL] + ([SCREEN_TOOL] if self.gui else [])
        system = SYSTEM + (GUI if self.gui else "") + (WEB if site else "")
        self.log("system", system)
        first = f"# Nhiệm vụ\n{instruction}\n\n# Hiện trạng máy làm việc\n{await self.survey(site)}"
        opening = [{"type": "text", "text": first}, *await self.screen(ZOOM_OUT if self.gui == "http" else [])] if self.gui else first
        messages = [{"role": "system", "content": system}, {"role": "user", "content": opening}]
        self.log("user", first)
        self.mails |= set(MAIL.findall(first.lower()))
        checked, warned, effort = False, False, ""
        for _ in range(MAX_STEPS):
            if self.elapsed() > self.stop_at:
                break
            reply = await self.ask(messages, tools, effort)
            effort, timing = "", self.timing
            choice, usage = reply.choices[0], reply.usage
            self.used[0] += usage.prompt_tokens
            self.used[1] += usage.completion_tokens
            message, calls = choice.message, choice.message.tool_calls or []
            messages.append({"role": "assistant", "content": clean(message.content or ""), **({"tool_calls": [
                {"id": c.id, "type": "function", "function": {"name": c.function.name, "arguments": clean(json.dumps(as_object(c.function.arguments), ensure_ascii=False))}}
                for c in calls]} if calls else {})})
            results = []
            try:
                for call in calls:
                    content = await self.call_tool(call)
                    messages.append({"role": "tool", "tool_call_id": call.id, "content": content})
                    shown = content if isinstance(content, str) else "\n".join(p.get("text", "[ảnh]") for p in content)
                    results.append({"source_call_id": call.id, "content": cut(shown, 4000)})
                    self.mails |= set(MAIL.findall(shown.lower()))
            finally:        # bị cắt giờ giữa lúc chạy công cụ thì câu trả lời này vẫn phải có trong nhật ký
                self.log_reply(reply, results, timing)
            if self.review and not self.reviewed:
                effort = "xhigh"
                await self.allow_writes()
            if not calls:
                if choice.finish_reason == "length":
                    effort = "low"      # V Flash hay suy nghĩ lan man tới khi bị cắt, lặp lại nhiều lượt
                    # V Pro thường bị cắt ngay trước lúc viết lệnh: đưa lại đoạn cuối để khỏi nghĩ lại từ đầu, mất thêm một phút
                    tail = (getattr(message, "reasoning_content", None) or "")[-2500:] if reply.model.endswith("v-pro") else ""
                    messages.append({"role": "user", "content": "Câu trả lời bị cắt vì quá dài. Suy nghĩ ngắn lại và gọi công cụ ngay."
                                     + f"\nĐoạn cuối phần bạn vừa nghĩ, làm tiếp từ đây, đừng nghĩ lại từ đầu:\n...{clean(tail)}" * bool(tail)})
                elif checked or self.elapsed() > self.warn_at:
                    break
                else:
                    checked, effort = True, "" if self.reviewed else "xhigh"       # đã rà soát kỹ trước khi ghi thì lượt này chỉ xem lại
                    messages.append({"role": "user", "content": CHECK + await self.sh(
                        "find /app/output -type f | head -40; for f in $(find /app/output -maxdepth 1 -type f -size -6k | head -4); do echo \"--- $f\"; cat \"$f\"; done")
                        + (SENT + await self.sh("tail -c 3000 /tmp/.da_gui 2>/dev/null || echo '(chưa có lần nào)'") if site else "")})
            elif self.elapsed() > self.warn_at and not warned:
                warned = True
                await self.allow_writes()
                messages.append({"role": "user", "content": f"Chỉ còn khoảng {self.stop_at - int(self.elapsed())} giây, có thể chỉ đủ một hai lượt gọi. Ngay lệnh tiếp theo phải hoàn tất phần còn lại VÀ ghi luôn tệp kết quả trong cùng lệnh đó. Chữ tiếng Việt vẫn phải đủ dấu."})
            self.drop_images(messages, keep=3 + bool(self.near) if self.gui else MAX_IMAGES)
            if usage.prompt_tokens > SHRINK_TOKENS:
                self.shrink(messages)

    async def survey(self, site) -> str:
        """Thông tin nạp sẵn để model khỏi tốn bước dò: danh sách tệp, tài liệu trong /app/files, trang đầu của web."""
        listing = await self.sh("find /app -type f -not -path '/app/output/*' -printf '%p (%s byte)\\n' | sort | head -80; "
                                "echo \"tổng $(find /app -type f -not -path '/app/output/*' | wc -l) tệp\"")
        docs = await self.sh("find /app/files -maxdepth 1 -type f \\( -name '*.pdf' -o -name '*.txt' -o -name '*.docx' \\) -size -400k 2>/dev/null "
                             "| sort | head -40 | tr '\\n' '\\0' | xargs -0 -r doc")
        # Quy chế quét: chép sẵn vào đề, vì kết quả công cụ cũ bị lược và model phải đọc lại nhiều lần
        scans, copied = re.findall(r"^=== (.+\.pdf)\n\([12] trang ảnh", docs, flags=re.M)[:8], ""
        if scans:
            try:
                copied = await asyncio.wait_for(self.view(scans, question=COPY_ALL), 60)
                copied = "# Bản chép từ các tệp quét ở trên (chỗ mờ, dấu tích, gạch ngang thì xem lại bằng view)\n" + (copied if isinstance(copied, str) else copied[0]["text"].rsplit("\n\n", 1)[0])
            except Exception as e:
                self.logger.warning("không chép được tài liệu quét: %s: %s", type(e).__name__, e)
        home = await self.shell(f"web {shlex.quote(site[1] or '/')}") if site else ""
        return "\n\n".join(part for part in (listing, cut(docs, 16_000) if "===" in docs else "", copied, home) if part)


def as_object(arguments: str | None) -> dict:
    try:
        value = json.loads(arguments or "{}")
        return value if isinstance(value, dict) else {}
    except ValueError:
        return {}
