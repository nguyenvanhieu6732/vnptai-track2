"""Tự kiểm vòng lặp của harness bằng model giả và container giả, không tốn token: python kiem_tra_harness.py [thư mục chứa harness/]"""
import asyncio
import json
import logging
import os
import sys
import tempfile
import time
import types
from pathlib import Path

sys.path.insert(0, sys.argv[1] if sys.argv[1:] else "bai_nop")
import httpx
import openai
from harbor.models.trajectories import Trajectory
from harness import agent as A
from openai.types.chat import ChatCompletion

logging.disable(logging.CRITICAL)
os.environ["VNPTAI_MODELS"] = "vnptai-hackathon-2026/v-flash,vnptai-hackathon-2026/v-swift,vnptai-hackathon-2026/v-pro"     # thứ tự của vòng 2
PRO, FLASH = "vnptai-hackathon-2026/v-pro", "vnptai-hackathon-2026/v-flash"
REQUEST = httpx.Request("POST", "http://x")


def http_error(kind, code):
    return kind("x", response=httpx.Response(code, request=REQUEST), body=None)


def answer(text="", calls=(), finish="stop", choices=True, think="", model=PRO):
    calls = [{"id": f"c{i}", "type": "function", "function": {"name": n, "arguments": a if isinstance(a, str) else json.dumps(a)}} for i, (n, a) in enumerate(calls)]
    message = {"role": "assistant", "content": text, **({"tool_calls": calls} if calls else {}), **({"reasoning_content": think} if think else {})}
    return ChatCompletion.model_validate({"id": "chatcmpl-1", "object": "chat.completion", "created": 1, "model": model,
                                          "choices": [{"index": 0, "finish_reason": finish, "message": message}] if choices else [],
                                          "usage": {"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15}})


class Env:
    """Container giả: `replies` là {đoạn lệnh: kết quả, lỗi hoặc số giây treo}."""
    def __init__(self, replies=()):
        self.replies, self.commands = dict(replies), []

    async def exec(self, command, cwd=None, env=None, timeout_sec=None, user=None):
        self.commands.append(command)
        value = next((v for k, v in self.replies.items() if k in command), "ok")
        if isinstance(value, Exception):
            raise value
        if isinstance(value, int):
            await asyncio.sleep(value)
        return types.SimpleNamespace(stdout=str(value), stderr="", return_code=0)

    async def upload_dir(self, *a):
        if error := self.replies.get("upload"):
            raise error

    upload_file = upload_dir


def play(script, env=None, instruction="Làm việc.", deadline=None):
    """Chạy trọn run() với đồng hồ giả. `script`: danh sách câu trả lời hay lỗi theo thứ tự, hoặc hàm nhận tên model."""
    clock, asked, told, pictures, box = [0.0], [], [], [], types.SimpleNamespace(n_input_tokens=None, n_output_tokens=None)

    async def create(model, messages, **options):
        json.dumps(messages, ensure_ascii=False).encode("utf-8")        # httpx mã hóa đúng như vậy
        assert [i for i, m in enumerate(messages) if m["role"] == "system"] == ([0] if "tools" in options else [])
        asked.append((model, options.get("reasoning_effort") or options.get("extra_body", {}).get("chat_template_kwargs", {}).get("enable_thinking")))
        told.append(messages[-1]["content"])
        pictures.append(json.dumps(messages).count("data:image"))
        value = script(model) if callable(script) else script.pop(0)
        if isinstance(value, Exception):
            raise value
        return value

    async def sleep(seconds):
        clock[0] += seconds

    async def close():
        pass

    class Agent(A.HarnessAgent):
        model_connection = types.SimpleNamespace(resolved_base_url="http://x", api_key="k")

    fake = {"time": types.SimpleNamespace(monotonic=lambda: clock[0]),
            "asyncio": types.SimpleNamespace(sleep=sleep, gather=asyncio.gather, Semaphore=asyncio.Semaphore, wait_for=asyncio.wait_for,
                                             timeout=lambda s: asyncio.timeout(deadline if deadline is not None else 60)),
            "openai": types.SimpleNamespace(**{k: getattr(openai, k) for k in ("APIError", "BadRequestError", "RateLimitError")},
                                            AsyncOpenAI=lambda **k: types.SimpleNamespace(chat=types.SimpleNamespace(completions=types.SimpleNamespace(create=create)), close=close))}
    real = {k: getattr(A, k) for k in fake}
    with tempfile.TemporaryDirectory() as folder:
        agent = Agent(logs_dir=Path(folder), model_name="openai/" + FLASH)
        env = env or Env()
        try:
            for k, v in fake.items():
                setattr(A, k, v)
            asyncio.run(agent.setup(env))
            try:
                asyncio.run(agent.run(instruction, env, box))
                error = None
            except Exception as e:
                error = type(e).__name__
        finally:
            for k, v in real.items():
                setattr(A, k, v)
        log = Path(folder, "trajectory.json")
        data = json.loads(log.read_text(encoding="utf-8")) if log.exists() else None
        if data and any(s["source"] == "agent" for s in data["steps"]):
            Trajectory.model_validate(data)
    return types.SimpleNamespace(error=error, asked=asked, told=told, pictures=pictures, steps=data["steps"] if data else [], tokens=box.n_input_tokens, seconds=clock[0], commands=env.commands)


shell = lambda command: ("shell", {"command": command})
done = lambda: [answer("xong"), answer("XONG")]

# bình thường: V Pro làm chính dù V Flash đứng đầu danh sách; tự kiểm một lượt rồi dừng
r = play([answer(calls=[shell("ls")]), *done()])
assert r.error is None and [m for m, _ in r.asked] == [PRO] * 3 and [e for _, e in r.asked] == ["medium", "medium", "xhigh"], r.asked
assert [s["source"] for s in r.steps] == ["system", "user", "agent", "agent", "agent"] and r.tokens == 30 and r.steps[2]["extra"]["response_id"]

# phản hồi rỗng, 500, mất kết nối: gọi lại chứ không vỡ
r = play([answer(choices=False), http_error(openai.InternalServerError, 500), openai.APIConnectionError(request=REQUEST), answer(calls=[shell("ls")]), *done()])
assert r.error is None and len(r.steps) == 5, r

# 429: nhờ V Flash ngay, trừ lượt rà soát (xhigh)
busy = lambda: http_error(openai.RateLimitError, 429)
r = play([busy(), answer(calls=[shell("ls")]), answer("xong"), busy(), answer("XONG")])
assert [m for m, _ in r.asked] == [PRO, FLASH, PRO, PRO, PRO], r.asked

# V Pro hỏng hẳn (429 hay 5xx): chờ tối đa hơn 90 giây một lần, các lượt sau không chờ lại
for error in (lambda: busy(), lambda: http_error(openai.InternalServerError, 503)):
    left = [answer(calls=[shell("ls")]), answer(calls=[shell("ls")]), *done()]
    r = play(lambda model: error() if model == PRO else left.pop(0))
    assert r.error is None and len(r.steps) == 6 and r.seconds < 130, (r.error, r.seconds, len(r.steps))
# task màn hình thì không nhờ: chưa làm được bước nào thì ném đúng lỗi của gateway (Harbor cho chạy lại), không phải TimeoutError
r = play(lambda model: busy(), instruction="http://gui.local:8000 1280x720")
assert r.error == "RateLimitError" and {m for m, _ in r.asked} == {PRO} and r.seconds > 550, r
# cả hai model hỏng giữa chừng: giữ phần đã làm
n = []
r = play(lambda model: n.append(1) or (answer(calls=[shell("ls")]) if len(n) == 1 else busy()))
assert r.error is None and len(r.steps) == 3 and r.tokens == 10, r

# suy nghĩ bị cắt: lượt sau hạ mức suy nghĩ
r = play([answer(finish="length"), *done()])
assert [e for _, e in r.asked] == ["medium", "low", "xhigh"] and r.told[1].endswith("gọi công cụ ngay."), r.asked
# V Pro thì được đưa lại đoạn cuối vừa nghĩ, V Flash thì không (hay lặp)
assert play([answer(finish="length", think="a" * 9000 + "viết lệnh"), *done()]).told[1].endswith("a" * 2491 + "viết lệnh")
assert "viết lệnh" not in play([answer(finish="length", think="viết lệnh", model=FLASH), *done()]).told[1]

# container lỗi, công cụ vỡ, tham số hỏng, công cụ lạ, ký tự surrogate lẻ: báo cho model rồi làm tiếp
env = Env({"no": RuntimeError("docker chết"), "upload": OSError("đầy đĩa")})
r = play([answer("\ud83d", [shell("no"), ("shell", '{"command": "a \\ud83d'), ("shell", '{"command": "a \\ud83d"}'), ("la", {}), ("view", {"files": [3]}), ("view", {})]), *done()], env)
assert r.error is None and len(r.steps) == 5, r
results = [x["content"] for x in r.steps[2]["observation"]["results"]]
assert len(results) == 6 and "docker chết" in results[0] and "tham số sai" in results[1] and "không có công cụ la" in results[3], results

# hết giờ khi công cụ đang treo: không ném lỗi, câu trả lời dở vẫn có trong nhật ký
r = play([answer(calls=[shell("treo")])], Env({"treo": 30}), deadline=1)
assert r.error is None and len(r.steps) == 3 and r.steps[2]["tool_calls"], r

# đọc ảnh hàng loạt: mọi lần gọi model đều có id trong nhật ký, kể cả lượt chép quy chế lúc khảo sát
pages = Env({"doc": "=== /app/files/quy_che.pdf\n(2 trang ảnh, không có chữ", "pdfinfo": "Pages:  2", "img": "A" * 300})
r = play([answer("1 => Điều 1\n2 => Điều 2"), answer(calls=[("view", {"files": ["/app/files/a.png"], "question": "gì"})]), answer("1 => mèo"), *done()], pages)
assert r.error is None and "quy_che.pdf#2 => Điều 2" in r.steps[1]["message"] and r.steps[1]["extra"]["reader_calls"][0]["response_id"], r.steps[1]
assert "Ảnh gốc" not in r.steps[1]["message"] and "a.png => mèo" in r.steps[2]["observation"]["results"][0]["content"] and r.steps[2]["extra"]["reader_calls"] and r.tokens == 50, r.steps[2]
# ít ảnh thì model chính nhận cả bản chép lẫn ảnh gốc, nhiều ảnh thì chỉ nhận bản chép
images = lambda r: sum(p["type"] == "image_url" for m in r.told if isinstance(m, list) for p in m if "Ảnh gốc" in m[0]["text"])
for count, shown in ((3, 3), (4, 0)):
    r = play([answer(calls=[("view", {"files": [f"/x/{i}.png" for i in range(count)], "question": "gì"})]), answer("1 => mèo"), *done()], Env({"img": "A" * 300}))
    assert images(r) == shown and "0.png => mèo" in r.steps[2]["observation"]["results"][0]["content"], (count, r.steps[2])

# ảnh đã xem nằm lại vài bước rồi bị lược, kể cả khi không có ảnh nào mới hơn
seen = answer(calls=[("view", {"files": ["/x/a.png"]})])
r = play([seen, *[answer(calls=[shell("ls")]) for _ in range(6)], *done()], Env({"img": "A" * 300}))
assert r.pictures[:7] == [0, 1, 1, 1, 1, 1, 0], r.pictures

# tệp nhiều trang đọc riêng, tối đa 6 trang một lượt; tệp một trang gộp 4 tệp một lượt
one_page = [(f"d{i}", "1") for i in range(5)]
assert A.groups([("a", "1"), ("b", "1"), ("b", "2"), ("c", "1"), *one_page, *(("e", str(i)) for i in range(8))]) == [
    [("a", "1")], [("b", "1"), ("b", "2")], [("c", "1"), *one_page[:3]], one_page[3:], [("e", str(i)) for i in range(6)], [("e", "6"), ("e", "7")]]
# bản chép bị cắt: đọc lại từng nửa; một trang mà vẫn bị cắt thì báo xem thẳng
ask = answer(calls=[("view", {"files": ["/x/a.png", "/x/b.png"], "question": "gì"})])
r = play([ask, answer("1 => lặp lặp", finish="length"), answer("1 => mèo"), answer("1 => lặp", finish="length"), *done()], Env({"img": "A" * 300}))
seen = r.steps[2]["observation"]["results"][0]["content"]
assert "a.png => mèo" in seen and "b.png => lặp" in seen and "không kèm question" in seen and "lặp lặp" not in seen and len(r.steps[2]["extra"]["reader_calls"]) == 3, seen

# task web: lượt tự kiểm nêu sự thật đã gửi gì lên phần mềm (V Flash từng kể "lập phiếu" mà chưa gửi lần nào); task tệp thì không
r = play([answer(calls=[shell("ls")]), *done()], Env({".da_gui": "(chưa có lần nào)"}), "Xử lý trên http://shop.local:8080/erp")
assert "CHƯA làm" in r.told[-1] and r.told[-1].endswith("(chưa có lần nào)"), r.told[-1]
assert "CHƯA làm" not in play([answer(calls=[shell("ls")]), *done()]).told[-1]
# lệnh ghi tự viết cũng bị giữ lại để rà soát, lệnh chỉ đọc thì không
for command in ("curl -X POST http://x", "curl http://x -d a=1", "urllib.request.Request('http://x/duyet', data=data)", "requests.post(u)"):
    r = play([answer(calls=[shell(command)]), *done()], instruction="Xử lý trên http://shop.local:8080/erp")
    assert "CHƯA GỬI GÌ CẢ" in r.steps[2]["observation"]["results"][0]["content"] and command not in r.commands, command
for command in ("curl -s http://x | cut -d ',' -f 2", "urllib.request.Request(u, headers=h)", "grep -n POST app.js"):
    assert command in play([answer(calls=[shell(command)]), *done()], instruction="Xử lý trên http://shop.local:8080/erp").commands, command

# nội dung tiếng Việt viết không dấu trong lệnh gửi: giữ lại nhắc đúng một lần; viết đủ dấu, tên trường, đường dẫn, lệnh không gửi gì thì cho qua
bare = "web /mail/send to=5 $'body=Xin chao quy khach,\\nTong cong: 92774000 đ'"
r = play([answer(calls=[shell(bare)]), answer(calls=[shell(bare)]), *done()], instruction="Xử lý trên http://shop.local:8080/erp")
assert "CHƯA CHẠY" in r.steps[2]["observation"]["results"][0]["content"] and r.commands.count(bare) == 1, r.commands
for command in ("web /mail/send $'body=Xin chào quý khách,\\nTổng cộng: 92774000 đ'", "web '/quan-ly/don-mua/nhap-kho' ma_kho=KHO-LB tong_tien=5",
                "python3 -c \"print('tong tien khach hang theo ngay')\"", 'web /x reason="Please check the order and send it back"'):
    assert not A.unaccented(command), command
assert A.unaccented("""python3 -c "from web import gui; gui('/x', {'note': 'Nhap theo phieu giao 0451 ngay 14/11'})\"""")

# địa chỉ email chưa hiện ra ở đâu: giữ lại nhắc một lần cho mỗi địa chỉ, chưa chạy gì; địa chỉ đã đọc hay lệnh chỉ đọc thì cho qua
guess, right = "web /mail/send to=doan@x.vn 'body=Tổng cộng: 5 đ'", "web /mail/send to=That@x.vn 'body=Tổng cộng: 5 đ'"
r = play([answer(calls=[shell("web /mail/M-1")]), answer(calls=[shell(guess)]), answer(calls=[shell(right)]), answer(calls=[shell(guess)]), *done()],
         Env({"/mail/M-1": "Từ: that@x.vn · Đến: ban@y.vn"}), "Xử lý trên http://shop.local:8080/erp")
assert "doan@x.vn chưa từng" in r.steps[3]["observation"]["results"][0]["content"] and [c for c in r.commands if "send" in c] == [right, guess], r.commands
assert "grep doan@x.vn a.txt" in play([answer(calls=[shell("grep doan@x.vn a.txt")]), *done()], instruction="Xử lý trên http://shop.local:8080/erp").commands

# actions của công cụ screen gửi dưới dạng danh sách, một thao tác, chuỗi JSON, chuỗi JSON kèm rác
agent, got = A.HarnessAgent.__new__(A.HarnessAgent), []
agent.gui = "x11"


async def screen(actions, zoom=""):
    got.append(actions)
    return "ok"

agent.screen = screen
one = {"type": "click", "x": 1, "y": 2}
for value in ([one], one, json.dumps([one]), json.dumps([one]) + '\n<parameter name="notes">abc'):
    call = types.SimpleNamespace(function=types.SimpleNamespace(name="screen", arguments=json.dumps({"actions": value})))
    assert asyncio.run(agent.call_tool(call)) == "ok"
assert got == [[one]] * 4, got

# cuộn trên X11 qua cuon.py, kết quả về thành lời báo; trình duyệt không có cuộn ngang thì báo cách khác
slide = A.script("x11", [{"type": "scroll", "x": 500, "y": 900, "dx": 1}, {"type": "scroll", "dy": -3}, {"type": "screenshot"}], 6)
assert "cuon.py 640 720 1 0" in slide and "cuon.py 640 400 0 -3" in slide and 'echo "@@CUON 2 $r"' in slide, slide
assert "@@LOI" in A.script("http", [{"type": "scroll", "x": 500, "y": 500, "dx": 1}], 6) and "phím right" in A.script("http", [{"type": "scroll", "dx": 1}], 6)
assert "@@CUON" not in A.script("http", [{"type": "scroll", "dy": 3}], 6)

# lần bấm cuối: chụp ngay trước khi bấm, trả kèm ảnh nhỏ có thước quanh chỗ đó; không bấm thì không có
press = A.script("http", [{"type": "click", "x": 500, "y": 20}, {"type": "click", "x": 46, "y": 875}, {"type": "key", "keys": "down"}, {"type": "screenshot"}], 6).split("\n")
taken = next(i for i, line in enumerate(press) if line.endswith("-o /tmp/truoc_bam.png"))
assert '"x": 640' in press[taken - 1] and '"y": 630' in press[taken + 1], press
assert press[-1] == "echo; echo '@@BAM 2 46,875'; img /tmp/truoc_bam.png 1 0,805,126,945 thuoc 46,875", press[-1]
# ảnh nhỏ quanh chỗ bấm bị bỏ ở lần gọi sau, ảnh cả màn hình thì còn
agent = A.HarnessAgent.__new__(A.HarnessAgent)
agent.gui, agent.near, photo = "http", None, "\n" + "A" * 300 + "\n"


async def shot(command, timeout=100):
    return "@@ANH 2 " + photo + ("@@BAM 1 5,6" + photo if "BAM" in command else "")

agent.sh = shot
first = asyncio.run(agent.screen([{"type": "click", "x": 5, "y": 6}]))
assert [p["type"] for p in first] == ["text", "image_url"] * 2 and "BẤM TRƯỢT" in first[2]["text"] and agent.near is first
second = asyncio.run(agent.screen([{"type": "key", "keys": "down"}]))
assert len(first) == len(second) == 2 and agent.near is None and "màn hình sau thao tác" in first[0]["text"]
# tên thao tác, tên trường model hay gửi nhầm
slips = A.script("http", [{"type": "left_click", "x": 1, "y": 1}, {"type": "key", "text": "Tab"}, {"type": "key", "keys": "ctrl+plus"}, {"type": "triple_click", "x": 1, "y": 1}, {"type": "zoom", "zoom": "0,0,9,9"}], 6)
assert '"keys": ["tab"]' in slips and '["ctrl", "="]' in slips and '["ctrl", "a"]' in slips and "@@ANH 5 0,0,9,9" in slips and "_click" not in slips and "loi 1 'thi" not in slips, slips
assert "xdotool key -- ctrl+slash" in A.script("x11", [{"type": "triple_click", "x": 1, "y": 1}], 6)
assert "BAM" not in A.script("x11", [{"type": "key", "keys": "down"}, {"type": "screenshot"}], 6)
print("ok")
