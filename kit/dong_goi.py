"""Đóng gói bài nộp vòng 2: dựng image từ bai_nop/, tự kiểm như tài liệu BTC, ghi dist/code.zip và dist/image.tar.gz.

    .venv/Scripts/python dong_goi.py            (Linux, WSL: .venv/bin/python dong_goi.py)

Gọi docker thẳng từ Python nên chạy được cả trong PowerShell: `docker save | gzip` của PowerShell làm hỏng file nhị phân.
"""
import gzip
import json
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

from track2.cli import KEY_NAME, load_env
from track2.pack import find_secret, sha256

KIT = Path(__file__).resolve().parent
SRC, DIST = KIT / "bai_nop", KIT / "dist"
IMAGE = "harness:v1"
MAX_IMAGE, MAX_CODE = 2 * 10**9, 10**9
REPORT = "bao_cao_ky_thuat.pdf"

# Chạy trong image với giới hạn của vòng 2: import lớp agent, in sha256 từng file của gói harness.
CHECK = """
import hashlib, importlib, importlib.metadata, json, platform, sys
from pathlib import Path
sys.path.insert(0, "")
from harbor.agents.base import BaseAgent
module, cls = sys.argv[1].split(":")
assert issubclass(getattr(importlib.import_module(module), cls), BaseAgent), "lớp agent phải là lớp con BaseAgent"
root = Path(module.split(".")[0])
print(json.dumps({"python": platform.python_version(), "harbor": importlib.metadata.version("harbor"),
                  "files": {p.as_posix(): hashlib.sha256(p.read_bytes()).hexdigest() for p in root.rglob("*") if p.is_file()}}))
"""


def docker(*args: str) -> str:
    done = subprocess.run(["docker", *args], stdout=subprocess.PIPE, text=True, encoding="utf-8")
    if done.returncode:
        raise SystemExit(f"docker {args[0]} lỗi, xem thông báo ở trên")
    return done.stdout


def main() -> None:
    agent = json.loads((SRC / "submission.json").read_text(encoding="utf-8"))["agent_import_path"]
    key = load_env(KIT / ".env.team").get(KEY_NAME)
    if not key:
        raise SystemExit(f".env.team chưa có {KEY_NAME}, không dò được key trong bài nộp")
    if leak := find_secret(SRC, [key]):
        raise SystemExit(f"{leak} chứa key gateway; bỏ key ra rồi chạy lại")

    # --provenance=false: không kèm bản kê "unknown/unknown", image.tar.gz chỉ còn đúng 1 image như BTC yêu cầu
    docker("build", "--platform", "linux/amd64", "--provenance=false", "-t", IMAGE, str(SRC))
    arch, _, workdir = docker("image", "inspect", "-f", "{{.Architecture}} {{.Config.WorkingDir}}", IMAGE).strip().partition(" ")
    assert arch == "amd64" and workdir, f"image sai kiến trúc hoặc thiếu WORKDIR: {arch} {workdir}"
    info = json.loads(docker(
        "run", "--rm", "--network", "none", "--read-only", "--user", "65534:65534", "--tmpfs", "/tmp:size=1g",
        "--tmpfs", "/work:size=1g", "-e", "HOME=/work", "--cap-drop", "ALL", "--security-opt", "no-new-privileges",
        "--memory", "4g", "--cpus", "2", "-e", "LITELLM_LOCAL_MODEL_COST_MAP=True", "--entrypoint", "python",
        IMAGE, "-c", CHECK, agent).splitlines()[-1])
    assert info["python"].startswith("3.12.") and info["harbor"] == "0.27.0", info

    files = {p.relative_to(SRC).as_posix(): p for p in sorted(SRC.rglob("*")) if p.is_file() and "__pycache__" not in p.parts}
    package = agent.split(":")[0].split(".")[0] + "/"
    local = {name: sha256(p) for name, p in files.items() if name.startswith(package)}
    if diff := sorted(n for n in local.keys() | info["files"].keys() if local.get(n) != info["files"].get(n)):
        raise SystemExit(f"mã trong image khác mã trong {SRC.name}: {', '.join(diff)}")

    DIST.mkdir(exist_ok=True)
    code, image = DIST / "code.zip", DIST / "image.tar.gz"
    with zipfile.ZipFile(code, "w", zipfile.ZIP_DEFLATED) as z:
        for name, path in files.items():
            z.write(path, name)
    save = subprocess.Popen(["docker", "save", IMAGE], stdout=subprocess.PIPE)
    with gzip.open(image, "wb", compresslevel=6) as out:
        shutil.copyfileobj(save.stdout, out, 1 << 20)
    if save.wait():
        raise SystemExit("docker save lỗi")

    print(f"OK {info['python']} harbor {info['harbor']}, {arch}, WORKDIR {workdir}, {len(local)} file mã khớp image")
    problems = []
    for path, limit in ((code, MAX_CODE), (image, MAX_IMAGE)):
        size = path.stat().st_size
        print(f"{sha256(path)}  {path.relative_to(KIT).as_posix()}  {size / 1e6:.1f} MB")
        if size > limit:
            problems.append(f"{path.name} vượt {limit / 1e9:.0f} GB")
    if REPORT not in files:
        problems.append(f"thiếu bai_nop/{REPORT} (bắt buộc, tối đa 5 trang)")
    if problems:
        sys.exit("CHƯA NỘP ĐƯỢC: " + "; ".join(problems))


if __name__ == "__main__":
    main()
