"""Vòng lặp xưởng game. Lệnh: init <git-url> | run | status"""
import fcntl
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from contextlib import contextmanager
from pathlib import Path

import requests
from dotenv import load_dotenv

from asset_generator import generate
from lessons import (
    approve_pending,
    build_lessons_block,
    list_pending,
    record_error_and_maybe_propose,
    reject_pending,
)
from playstore_research import fetch_playstore_reviews
from r2_sync import (
    is_configured as r2_configured,
    make_backup_zip,
    restore_backup,
    sync_assets,
    upload_backup,
)

APP = Path(os.environ.get("GF_APP", Path(__file__).resolve().parent))
load_dotenv(APP / ".env")
REPO, DATA = APP / "workspace", APP / "data"
BACKLOG = DATA / "backlog.json"
GDD_PENDING = DATA / "gdd_pending.json"
PLAYSTORE_REPORT = DATA / "playstore_report.json"
AUTOPILOT_FLAG = DATA / "autopilot.on"
LESSONS_LEARNED = APP / "LESSONS_LEARNED.md"
LESSONS_PENDING = DATA / "LESSONS_PENDING.md"
LESSONS_LOCK = DATA / "lessons.lock"
CC0_DIR = Path(os.environ.get("GF_CC0_DIR", str(APP / "cc0-library")))
WEB_DIR = Path(os.environ.get("GF_WEB_DIR", str(DATA / "web-preview")))
WEB_URL = os.environ.get("GF_WEB_URL", "").strip()
if WEB_URL and not WEB_URL.endswith("/") and not WEB_URL.endswith(".html"):
    WEB_URL += "/"
ENABLE_SCREENSHOT = os.environ.get("GF_SCREENSHOT", "1").strip().lower() in ("1", "true", "yes")
ENABLE_WEB_EXPORT = os.environ.get("GF_WEB_EXPORT", "1").strip().lower() in ("1", "true", "yes")
ENABLE_REVIEW = os.environ.get("GF_REVIEW", "1").strip().lower() in ("1", "true", "yes")
BRANCH = "auto-dev"
SANDBOX_ROOT = os.environ.get("GF_SANDBOX_ROOT", "/var/lib/gf-sandbox")
SANDBOX_USER = os.environ.get("GF_SANDBOX_USER", "gamerun")
GATEWAY = os.environ.get("MAGPIE_URL", "http://127.0.0.1:3425/v1")
WORKER_MODE = os.environ.get("GF_WORKER_MODE", "aider").strip().lower()
AIDER_BIN = os.environ.get("GF_AIDER_BIN", str(APP / "venv/bin/aider"))
ALLOWED = {"scripts": {".gd"}, "scenes": {".tscn", ".tres"}, "assets": {".tres", ".json"}, "tests": {".gd"}}
ANSI = re.compile(r"\x1b\[[0-9;]*m")
BAD_LOG = re.compile(r"SCRIPT ERROR|Parse Error|^ERROR:|Failed to load|GATE_FAIL", re.M)
JSON_FENCE = re.compile(r"```(?:json)?\s*(\{.*?\})\s*```", re.S)
DOC_INDEX_LINE = re.compile(r"^-\s+(docs/[\w./-]+\.md)\s*\|\s*keys:\s*([^|]+)(?:\|.*)?$", re.I)

GATE_GD = '''extends Node

func _ready() -> void:
\t_walk("res://")
\t_run_tests()
\tprint("GATE_DONE")
\tget_tree().quit()

func _walk(dir: String) -> void:
\tfor d in DirAccess.get_directories_at(dir):
\t\tif not d.begins_with("."):
\t\t\t_walk(dir.path_join(d))
\tfor f in DirAccess.get_files_at(dir):
\t\tif f.get_extension() in ["gd", "tscn", "tres"] and not f.begins_with("__gate__"):
\t\t\tvar res := load(dir.path_join(f))
\t\t\tif res == null:
\t\t\t\tprint("GATE_FAIL load ", dir.path_join(f))
\t\t\telif res is PackedScene:
\t\t\t\tvar node: Node = res.instantiate()
\t\t\t\tif node == null:
\t\t\t\t\tprint("GATE_FAIL instantiate ", dir.path_join(f))
\t\t\t\telse:
\t\t\t\t\tnode.free()

func _run_tests() -> void:
\tif not DirAccess.dir_exists_absolute("res://tests"):
\t\treturn
\tvar files: PackedStringArray = DirAccess.get_files_at("res://tests")
\tfiles.sort()
\tfor f in files:
\t\tif f.begins_with("test_") and f.ends_with(".gd"):
\t\t\tvar path := "res://tests/" + f
\t\t\tvar scr = load(path)
\t\t\tif scr == null:
\t\t\t\tprint("GATE_FAIL test load ", path)
\t\t\t\tcontinue
\t\t\tvar obj = scr.new()
\t\t\tif obj == null:
\t\t\t\tprint("GATE_FAIL test new ", path)
\t\t\t\tcontinue
\t\t\tfor m in obj.get_method_list():
\t\t\t\tvar mname: String = m["name"]
\t\t\t\tif mname.begins_with("test_"):
\t\t\t\t\tvar res = obj.call(mname)
\t\t\t\t\tif res is bool and not res:
\t\t\t\t\t\tprint("GATE_FAIL ", path, "::", mname)
\t\t\t\t\telif res is String and res != "":
\t\t\t\t\t\tprint("GATE_FAIL ", path, "::", mname, " ", res)
\t\t\tif obj is Node:
\t\t\t\tobj.free()
'''
GATE_TSCN = '''[gd_scene format=3]

[ext_resource type="Script" path="res://__gate__.gd" id="1"]

[node name="Gate" type="Node"]
script = ExtResource("1")
'''
SHOT_GD = '''extends Node

var _frames := 0

func _ready() -> void:
\tvar main_path: String = ProjectSettings.get_setting("application/run/main_scene", "")
\tif main_path != "":
\t\tvar packed = load(main_path)
\t\tif packed is PackedScene:
\t\t\tvar inst: Node = packed.instantiate()
\t\t\tif inst != null:
\t\t\t\tadd_child(inst)

func _process(_delta: float) -> void:
\t_frames += 1
\tif _frames >= 15:
\t\tvar img := get_viewport().get_texture().get_image()
\t\tif img != null:
\t\t\timg.save_png("res://__shot__.png")
\t\tget_tree().quit()
'''
SHOT_TSCN = '''[gd_scene format=3]

[ext_resource type="Script" path="res://__shot__.gd" id="1"]

[node name="Shot" type="Node"]
script = ExtResource("1")
'''
EXPORT_PRESETS_WEB = '''[preset.0]

name="Web"
platform="Web"
runnable=true
dedicated_server=false
custom_features=""
export_filter="all_resources"
include_filter=""
exclude_filter=""
export_path=""
'''


# ---------- backlog (dùng chung với bot, có khóa) ----------
@contextmanager
def backlog():
    DATA.mkdir(parents=True, exist_ok=True)
    with open(DATA / "backlog.lock", "w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        tasks = json.loads(BACKLOG.read_text(encoding="utf-8")) if BACKLOG.exists() else []
        yield tasks
        tmp = BACKLOG.with_suffix(".tmp")
        tmp.write_text(json.dumps(tasks, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(BACKLOG)


def add_task(title, files=(), status="pending", description=""):
    with backlog() as tasks:
        tid = f"T{max([int(t['id'][1:]) for t in tasks] or [0]) + 1:03d}"
        tasks.append({"id": tid, "title": title, "description": description,
                      "files": list(files), "status": status})
    return tid


def set_status(tid, status):
    with backlog() as tasks:
        for t in tasks:
            if t["id"] == tid:
                t["status"] = status
                return True
    return False


# ---------- tiện ích ----------
def notify(text, photo=None):
    print(text, flush=True)
    token, chat = os.environ.get("TELEGRAM_BOT_TOKEN"), os.environ.get("TELEGRAM_CHAT_ID")
    if not (token and chat):
        return
    try:
        if photo:
            caption = text if len(text) <= 1000 else text.splitlines()[0][:1000]
            r = requests.post(
                f"https://api.telegram.org/bot{token}/sendPhoto",
                data={"chat_id": chat, "caption": caption},
                files={"photo": ("preview.png", photo, "image/png")},
                timeout=30,
            )
            if r.ok and len(text) <= 1000:
                return
        requests.post(f"https://api.telegram.org/bot{token}/sendMessage",
                      json={"chat_id": chat, "text": text[:4000]}, timeout=20)
    except requests.RequestException as e:
        print("Telegram lỗi:", type(e).__name__)


def ask(group, system, user):
    r = requests.post(f"{GATEWAY}/chat/completions", timeout=600,
                      headers={"Authorization": f"Bearer {os.environ.get('MAGPIE_GATEWAY_KEY', 'magpie')}"},
                      json={"model": f"group/{group}", "messages": [
                          {"role": "system", "content": system},
                          {"role": "user", "content": user}]})
    r.raise_for_status()
    return r.json()["choices"][0]["message"]["content"]


def parse_json(text):
    m = JSON_FENCE.search(text)
    if m:
        try:
            return json.loads(m.group(1))
        except json.JSONDecodeError:
            pass
    start, end = text.find("{"), text.rfind("}")
    if start < 0 or end < start:
        raise ValueError("Model không trả về JSON")
    return json.loads(text[start:end + 1])


def git(*args):
    return subprocess.run(["git", "-C", str(REPO), *args], check=True,
                          capture_output=True, text=True, timeout=300).stdout.strip()


def reset_repo():
    """workspace là bản clone riêng của bot: mọi thay đổi chưa push đều bị xóa."""
    git("fetch", "-q", "origin", BRANCH)
    git("checkout", "-q", "-f", BRANCH)
    git("reset", "-q", "--hard", f"origin/{BRANCH}")
    git("clean", "-q", "-fd")


def read(path, limit=20000):
    p = REPO / path
    if p.is_file() and not p.is_symlink() and p.resolve().is_relative_to(REPO.resolve()):
        return p.read_text(encoding="utf-8", errors="replace")[:limit]
    return ""


# ---------- Quality Gate ----------
def godot(project, *args):
    cmd = ["/usr/bin/timeout", "-k", "5", "180", "/usr/local/bin/godot",
           "--headless", "--path", str(project), *args]
    if SANDBOX_USER:
        cmd = ["sudo", "-n", "-H", "-u", SANDBOX_USER, *cmd]
    p = subprocess.run(cmd, cwd=project, capture_output=True, text=True, errors="replace",
                       env={"PATH": "/usr/bin:/bin", "HOME": os.environ.get("HOME", "/tmp")})
    return p.returncode, p.stdout + p.stderr


def _prepare_sandbox_project(box):
    box.chmod(0o2770)
    project = box / "game"
    old = os.umask(0o007)
    try:
        shutil.copytree(REPO, project, symlinks=False,
                        ignore=shutil.ignore_patterns(".git", ".godot"),
                        copy_function=shutil.copyfile)
        for root, _, files in os.walk(project):
            os.chmod(root, 0o2770)
            for fn in files:
                os.chmod(Path(root) / fn, 0o660)
    finally:
        os.umask(old)
    return project


def quality_gate():
    box = Path(tempfile.mkdtemp(dir=SANDBOX_ROOT))
    try:
        project = _prepare_sandbox_project(box)
        old = os.umask(0o007)
        try:
            (project / "__gate__.gd").write_text(GATE_GD, encoding="utf-8")
            (project / "__gate__.tscn").write_text(GATE_TSCN, encoding="utf-8")
        finally:
            os.umask(old)
        steps = [("import", ["--import"]),
                 ("load", ["res://__gate__.tscn", "--quit-after", "600"])]
        if "run/main_scene" in read("project.godot"):
            steps.append(("run", ["--quit-after", "120"]))
        for name, args in steps:
            code, log = godot(project, *args)
            log = "\n".join(l for l in ANSI.sub("", log).splitlines()
                            if l.strip() and not l.startswith(("[ ", "[  ", "[1", "[9", "[ DONE")))
            bad = code != 0 or BAD_LOG.search(log) or (name == "load" and "GATE_DONE" not in log)
            if bad:
                return False, f"[bước {name}, exit {code}]\n{log[-4000:]}"
        return True, ""
    finally:
        shutil.rmtree(box, ignore_errors=True)


def capture_screenshot():
    """Chụp ảnh scene qua xvfb-run + OpenGL3 software trong sandbox gamerun (lỗi không block task)."""
    if not ENABLE_SCREENSHOT or not shutil.which("xvfb-run") or "run/main_scene" not in read("project.godot"):
        return None
    box = Path(tempfile.mkdtemp(dir=SANDBOX_ROOT))
    try:
        project = _prepare_sandbox_project(box)
        old = os.umask(0o007)
        try:
            (project / "__shot__.gd").write_text(SHOT_GD, encoding="utf-8")
            (project / "__shot__.tscn").write_text(SHOT_TSCN, encoding="utf-8")
        finally:
            os.umask(old)
        godot(project, "--import")
        cmd = [
            "/usr/bin/timeout", "-k", "5", "60",
            "/usr/bin/xvfb-run", "-a",
            "/usr/local/bin/godot", "--rendering-driver", "opengl3",
            "--path", str(project), "res://__shot__.tscn", "--quit-after", "300",
        ]
        if SANDBOX_USER:
            cmd = ["sudo", "-n", "-H", "-u", SANDBOX_USER, *cmd]
        subprocess.run(cmd, cwd=project, capture_output=True, text=True, errors="replace",
                       env={"PATH": "/usr/bin:/bin", "HOME": os.environ.get("HOME", "/tmp")})
        shot = project / "__shot__.png"
        if shot.is_file() and shot.stat().st_size > 0:
            return shot.read_bytes()
        return None
    except Exception as e:
        print("Chụp ảnh lỗi (bỏ qua):", type(e).__name__, e)
        return None
    finally:
        shutil.rmtree(box, ignore_errors=True)


def export_web(tag=""):
    """Export bản Web (HTML5) trong sandbox gamerun và cập nhật thư mục web-preview."""
    if not (REPO / "project.godot").is_file():
        return False, "Chưa có project.godot trong workspace."
    box = Path(tempfile.mkdtemp(dir=SANDBOX_ROOT))
    try:
        project = _prepare_sandbox_project(box)
        out_dir = box / "web_out"
        old = os.umask(0o007)
        try:
            out_dir.mkdir(parents=True, exist_ok=True)
            out_dir.chmod(0o2770)
            presets = project / "export_presets.cfg"
            if not presets.is_file():
                presets.write_text(EXPORT_PRESETS_WEB, encoding="utf-8")
                os.chmod(presets, 0o660)
        finally:
            os.umask(old)
        godot(project, "--import")
        code, log = godot(project, "--export-release", "Web", str(out_dir / "index.html"))
        if code != 0 or not (out_dir / "index.html").is_file():
            return False, f"Export Web lỗi (exit {code}): {log[-600:]}"
        WEB_DIR.parent.mkdir(parents=True, exist_ok=True)
        staging = WEB_DIR.parent / f"{WEB_DIR.name}.tmp"
        if staging.exists():
            shutil.rmtree(staging, ignore_errors=True)
        shutil.copytree(out_dir, staging, copy_function=shutil.copyfile)
        if WEB_DIR.exists():
            shutil.rmtree(WEB_DIR, ignore_errors=True)
        staging.replace(WEB_DIR)
        if WEB_URL:
            sep = "&" if "?" in WEB_URL else "?"
            url = f"{WEB_URL}{sep}v={tag}" if tag else WEB_URL
            return True, url
        return True, str(WEB_DIR)
    except Exception as e:
        return False, f"Export Web lỗi: {type(e).__name__}: {e}"
    finally:
        shutil.rmtree(box, ignore_errors=True)


def backup_now():
    zip_path, count = make_backup_zip(APP, DATA)
    r2_key = None
    if r2_configured():
        try:
            r2_key = upload_backup(zip_path)
        except Exception as e:
            print("Upload backup R2 lỗi:", type(e).__name__, e)
    return zip_path, count, r2_key


def restore_now():
    ok, msg = restore_backup(APP, DATA)
    sync_msg = ""
    if r2_configured():
        _, _, sync_msg = sync_assets(CC0_DIR)
    return ok, f"{msg}\n{sync_msg}".strip()


def sync_assets_now():
    return sync_assets(CC0_DIR)


# ---------- Worker ----------
def safe_path(rel):
    parts = Path(rel).parts
    if (len(parts) < 2 or parts[0] not in ALLOWED or ".." in parts or parts[-1].startswith(".")
            or Path(rel).suffix not in ALLOWED[parts[0]]):
        raise ValueError(f"Không được ghi: {rel}")
    target = REPO / rel
    if target.is_symlink() or not target.resolve().is_relative_to(REPO.resolve()):
        raise ValueError(f"Đường dẫn thoát khỏi repo: {rel}")
    return target


def changed_files():
    out = subprocess.run(
        ["git", "-C", str(REPO), "status", "--porcelain", "-uall"],
        check=True, capture_output=True, text=True, timeout=300,
    ).stdout
    paths = []
    for line in out.splitlines():
        if len(line) < 4:
            continue
        rel = line[3:].strip()
        if " -> " in rel:
            rel = rel.split(" -> ", 1)[1].strip()
        paths.append(rel.strip('"'))
    return paths


def ensure_git_exclude():
    exclude = REPO / ".git/info/exclude"
    if not exclude.parent.is_dir():
        return
    text = exclude.read_text(encoding="utf-8") if exclude.exists() else ""
    if ".aider*" not in text.splitlines():
        with open(exclude, "a", encoding="utf-8") as f:
            if text and not text.endswith("\n"):
                f.write("\n")
            f.write(".aider*\n")


def validate_changes(generated=()):
    gen = set(generated)
    changed = [rel for rel in changed_files() if rel not in gen]
    if not changed:
        return
    if len(changed) > 8:
        raise ValueError(f"Sửa quá nhiều file ({len(changed)} > 8): {', '.join(changed[:8])}")
    for rel in changed:
        if rel == "ASSETS.md":
            p = REPO / rel
            if p.is_symlink() or not p.resolve().is_relative_to(REPO.resolve()):
                raise ValueError(f"Đường dẫn thoát khỏi repo: {rel}")
            continue
        safe_path(rel)


def append_placeholders(placeholders):
    manifest = REPO / "ASSETS.md"
    existing = set(manifest.read_text(encoding="utf-8").splitlines()) if manifest.exists() else set()
    lines = []
    for p in placeholders or []:
        s = str(p).strip()
        if s.startswith("res://assets/") and "\n" not in s:
            line = f"- [PLACEHOLDER] {s}"
            if line not in existing:
                existing.add(line)
                lines.append(line + "\n")
    if lines:
        with open(manifest, "a", encoding="utf-8") as f:
            f.write("".join(lines))


def select_docs(task, limit=3):
    """Chọn tối đa `limit` file trong docs/*.md khớp với task (theo docs/index.md)."""
    docs_dir = REPO / "docs"
    if not docs_dir.is_dir():
        return []
    explicit = set(task.get("docs") or [])
    context = f"{task.get('title', '')} {task.get('description', '')} {' '.join(task.get('files', []))}".lower()
    entries = {}
    idx = docs_dir / "index.md"
    if idx.is_file():
        for line in idx.read_text(encoding="utf-8", errors="replace").splitlines():
            m = DOC_INDEX_LINE.match(line.strip())
            if m:
                rel = m.group(1).strip()
                keys = [k.strip().lower() for k in m.group(2).split(",") if k.strip()]
                entries[rel] = keys
    for p in sorted(docs_dir.rglob("*.md")):
        if p.name == "index.md" or p.is_symlink():
            continue
        rel = p.relative_to(REPO).as_posix()
        entries.setdefault(rel, [])
    scored = []
    for rel, keys in entries.items():
        p = REPO / rel
        if not p.is_file() or p.is_symlink() or not p.resolve().is_relative_to(docs_dir.resolve()):
            continue
        stem = p.stem.lower().replace("_", " ").replace("-", " ")
        score = (100 if rel in explicit else 0) + sum(2 for k in keys if k in context)
        if stem and stem in context:
            score += 1
        if score > 0:
            scored.append((score, rel))
    scored.sort(key=lambda x: (-x[0], x[1]))
    return [rel for _, rel in scored[:limit]]


def lint_docs():
    """Kiểm tra độ khớp giữa docs/, ASSETS.md và cấu trúc code thật trong repo."""
    issues = []
    docs_dir = REPO / "docs"
    indexed = set()
    idx = docs_dir / "index.md"
    if idx.is_file():
        for line in idx.read_text(encoding="utf-8", errors="replace").splitlines():
            m = DOC_INDEX_LINE.match(line.strip())
            if m:
                rel = m.group(1).strip()
                indexed.add(rel)
                if not (REPO / rel).is_file():
                    issues.append(f"- docs/index.md trỏ tới file không tồn tại: {rel}")
    if docs_dir.is_dir():
        for p in sorted(docs_dir.rglob("*.md")):
            if p.name == "index.md":
                continue
            rel = p.relative_to(REPO).as_posix()
            if rel not in indexed:
                issues.append(f"- Trang mồ côi chưa khai báo trong docs/index.md: {rel}")
    for line in read("ASSETS.md").splitlines():
        m = re.search(r"\[READY\]\s+res://(assets/[\w./-]+)", line)
        if m and not (REPO / m.group(1)).is_file():
            issues.append(f"- ASSETS.md đánh dấu [READY] nhưng thiếu file: {m.group(1)}")

    tree = "\n".join(git("ls-files").splitlines()[:300]) if (REPO / ".git").exists() else ""
    doc_snippets = []
    if idx.is_file():
        doc_snippets.append(f"--- docs/index.md ---\n{read('docs/index.md', 4000)}")
    if docs_dir.is_dir():
        for p in sorted(docs_dir.rglob("*.md"))[:12]:
            if p.name != "index.md":
                rel = p.relative_to(REPO).as_posix()
                doc_snippets.append(f"--- {rel} ---\n{read(rel, 2000)}")

    ai_report = ""
    try:
        ai_report = ask(
            "game-free",
            "Bạn là kỹ sư QA kiểm tra tài liệu game Godot 4.8. Đối chiếu GDD/docs/ASSETS với cây file thật, "
            "chỉ ra ngắn gọn tối đa 5 gạch đầu dòng tiếng Việt về điểm mâu thuẫn, tài liệu lỗi thời hoặc file thiếu/thừa.",
            f"# GDD\n{read('GDD.md', 6000)}\n# ASSETS\n{read('ASSETS.md', 4000)}\n"
            f"# DOCS\n{''.join(doc_snippets)[:12000]}\n# FILE TRONG REPO\n{tree}",
        ).strip()
    except (requests.RequestException, KeyError, ValueError) as e:
        ai_report = f"(Bỏ qua kiểm tra AI do gateway lỗi: {type(e).__name__})"

    parts = ["KẾT QUẢ LINT TÀI LIỆU:"]
    parts.append("Kiểm tra tự động:\n" + ("\n".join(issues) if issues else "- Không có lỗi đường dẫn / trang mồ côi."))
    if ai_report:
        parts.append("Nhận xét đối chiếu:\n" + ai_report)
    return "\n\n".join(parts)[:3900]


def work_json(task, error_log, group, lessons):
    system = ("Bạn là lập trình viên Godot 4.8. Chỉ trả về JSON: "
              '{"files":[{"path":"scripts/x.gd","content":"..."}],'
              '"placeholders":["res://assets/x.png 32x32 #ffcc00"],"note":"tóm tắt ngắn"}. '
              "content là TOÀN BỘ file. Chỉ ghi vào scripts/, scenes/, assets/, tests/.\n" + lessons)
    tree = "\n".join(git("ls-files", "--cached", "--others", "--exclude-standard").splitlines()[:300])
    wanted = dict.fromkeys(["project.godot", *task.get("files", []), *changed_files()])
    current = "\n".join(f"--- {f} ---\n{read(f)}" for f in wanted)
    doc_files = (["docs/index.md"] if (REPO / "docs/index.md").is_file() else []) + select_docs(task)
    docs_block = "\n".join(f"--- {f} ---\n{read(f, 6000)}" for f in dict.fromkeys(doc_files))
    user = (f"# GDD\n{read('GDD.md')}\n# RULES\n{read('RULES.md')}\n# ASSETS\n{read('ASSETS.md')}\n"
            + (f"# DOCS LIÊN QUAN\n{docs_block}\n" if docs_block else "")
            + f"# File trong repo\n{tree}\n# Nội dung hiện tại\n{current}\n"
            + f"# Task {task['id']}: {task['title']}\n{task.get('description', '')}")
    if error_log:
        user += f"\n# Lần trước lỗi, hãy sửa\n{error_log}"
    data = parse_json(ask(group, system, user))
    files = data.get("files") or []
    if not 0 < len(files) <= 6:
        raise ValueError("Phải ghi từ 1 đến 6 file")
    targets = [(safe_path(f["path"]), f["content"]) for f in files]  # kiểm tra hết rồi mới ghi
    for path, content in targets:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")
    append_placeholders(data.get("placeholders"))
    return str(data.get("note", ""))


def auto_pick_files(task, limit=8):
    """Tự động chọn các file code/scene liên quan trong repo khi user không ghi tên file."""
    tracked = git("ls-files", "--cached", "--others", "--exclude-standard").splitlines()
    code_files = [
        f for f in tracked
        if len(Path(f).parts) >= 2
        and Path(f).parts[0] in ("scripts", "scenes", "tests")
        and Path(f).suffix in (".gd", ".tscn", ".tres")
        and (REPO / f).is_file()
    ]
    if len(code_files) <= limit:
        return code_files
    context = f"{task.get('title', '')} {task.get('description', '')}".lower()
    tokens = {t for t in re.split(r"[^a-z0-9]+", context) if len(t) > 2}

    def score(path):
        p_low = path.lower()
        s = sum(3 for t in tokens if t in p_low)
        if path in ("scenes/main.tscn", "scripts/main.gd"):
            s += 2
        return s

    code_files.sort(key=lambda p: (-score(p), p))
    return code_files[:limit]


def work_aider(task, error_log, group, lessons, generated=()):
    aider_cmd = AIDER_BIN if Path(AIDER_BIN).is_file() else shutil.which("aider")
    if not aider_cmd:
        raise RuntimeError(f"Không tìm thấy aider tại {AIDER_BIN}")
    ensure_git_exclude()
    tree = "\n".join(git("ls-files", "--cached", "--others", "--exclude-standard").splitlines()[:200])
    prompt_parts = [
        f"Bạn là lập trình viên Godot 4.8. Thực hiện task {task['id']}: {task['title']}",
        task.get("description", ""),
        "Quy tắc bắt buộc:",
        "- CHỈ được tạo hoặc sửa file trong scripts/ (.gd), scenes/ (.tscn, .tres), assets/ (.tres, .json), tests/ (.gd) và ASSETS.md.",
        "- KHÔNG sửa project.godot, GDD.md, RULES.md hay bất kỳ file nào khác.",
        "- Tự chọn các file phù hợp trong repo hoặc tự tạo file mới nếu cần.",
        "- Nếu viết unit test trong tests/test_*.gd (extends RefCounted), mỗi hàm `test_*()` trả về `true` (hoặc `\"\"`) khi đạt, `false` hoặc chuỗi lỗi khi sai.",
        "- Nếu cần ảnh PNG, âm thanh WAV hoặc model 3D GLB mới, thêm dòng `- [PLACEHOLDER] res://assets/<ten>.png 32x32 #ffcc00`, "
        "`- [PLACEHOLDER] res://assets/<ten>.wav 0.2s 440hz` hoặc `- [PLACEHOLDER] res://assets/<ten>.glb <tu khoa>` vào ASSETS.md.",
        f"Danh sách file hiện có trong repo:\n{tree}",
        lessons,
    ]
    if task.get("files"):
        prompt_parts.append("Gợi ý file liên quan của task: " + ", ".join(task["files"]))
    if error_log:
        prompt_parts.append(f"Lần trước bị lỗi sau, hãy sửa dứt điểm:\n{error_log}")
    message = "\n\n".join(p for p in prompt_parts if p)

    read_only = [f for f in ("GDD.md", "RULES.md", "project.godot", "docs/index.md") if (REPO / f).is_file()]
    for f in select_docs(task):
        if f not in read_only:
            read_only.append(f)
    gen = set(generated)
    requested = [f for f in task.get("files", []) if (REPO / f).is_file()]
    candidates = requested if requested else auto_pick_files(task)
    editable = []
    for f in dict.fromkeys([*candidates, *changed_files(), "ASSETS.md"]):
        if f not in read_only and f not in gen and (REPO / f).is_file():
            editable.append(f)

    env = os.environ.copy()
    env["OPENAI_API_BASE"] = GATEWAY
    env["OPENAI_API_KEY"] = os.environ.get("MAGPIE_GATEWAY_KEY", "magpie")

    with tempfile.NamedTemporaryFile("w", suffix=".txt", delete=False, encoding="utf-8") as mf:
        mf.write(message)
        msg_path = Path(mf.name)
    try:
        cmd = [
            str(aider_cmd),
            "--yes-always",
            "--no-auto-commits",
            "--no-dirty-commits",
            "--no-gitignore",
            "--no-auto-lint",
            "--no-check-update",
            "--no-show-model-warnings",
            "--no-stream",
            "--chat-history-file", os.devnull,
            "--input-history-file", os.devnull,
            "--model", f"openai/group/{group}",
            "--message-file", str(msg_path),
        ]
        for f in read_only:
            cmd.extend(["--read", f])
        cmd.extend(editable)
        p = subprocess.run(cmd, cwd=REPO, env=env, capture_output=True, text=True,
                           errors="replace", timeout=600)
    finally:
        msg_path.unlink(missing_ok=True)

    output = ANSI.sub("", (p.stdout or "") + "\n" + (p.stderr or "")).strip()
    if p.returncode != 0:
        if any(k in output.lower() for k in ("connection refused", "connection error", "timed out", "rate limit", "401", "502", "503")):
            raise requests.RequestException(output[-400:])
        raise ValueError(f"Aider thoát mã {p.returncode}: {output[-800:]}")
    validate_changes(generated=gen)
    edited = [f for f in changed_files() if f not in gen]
    if not edited:
        raise ValueError(f"Aider chưa tạo/sửa file nào. Output cuối:\n{output[-500:]}")
    return f"Aider ({group}) đã cập nhật {len(edited)} file."


def work(task, error_log, group, generated=()):
    lessons = build_lessons_block(task, error_log, path=APP / "LESSONS_LEARNED.md")
    if not lessons:
        print("CẢNH BÁO: không có bài học nào được nạp")
    if WORKER_MODE == "aider":
        return work_aider(task, error_log, group, lessons, generated=generated)
    return work_json(task, error_log, group, lessons)


def propose():
    with backlog() as tasks:
        if any(t["status"] == "proposed" for t in tasks):
            return
        done = [t["title"] for t in tasks if t["status"] == "done"]
    data = parse_json(ask("game-lead",
                          'Đề xuất tối đa 3 task code/scene nhỏ (mỗi task 1-2 file trong scripts/, scenes/, assets/, tests/; '
                          'KHÔNG đề xuất task sửa GDD.md hay docs/) trong phạm vi GDD. Chỉ trả về JSON '
                          '{"tasks":[{"title":"","description":"","files":["scripts/a.gd"]}]}',
                          f"{read('GDD.md')}\nĐã xong: {done}"))
    proposed = data.get("tasks")
    if not isinstance(proposed, list) or not proposed:
        raise ValueError("Model không trả về danh sách tasks hợp lệ")
    ids = [add_task(t["title"], t.get("files", []), "proposed", t.get("description", ""))
           for t in proposed[:3] if isinstance(t, dict) and t.get("title")]
    notify(f"Hết task. Đề xuất mới: {', '.join(ids)}. Xem /backlog rồi /approve <id>.")


def review_changes(task):
    """Reviewer độc lập (group/game-lead) soi diff sau khi pass Quality Gate, trước khi commit."""
    diff_parts = []
    tracked_diff = git("diff")
    if tracked_diff:
        diff_parts.append(tracked_diff)
    untracked = git("ls-files", "--others", "--exclude-standard").splitlines()
    for rel in untracked:
        if Path(rel).suffix.lower() in (".gd", ".tscn", ".tres", ".json", ".md"):
            diff_parts.append(f"--- NEW FILE: {rel} ---\n{read(rel)[:3000]}")
    combined = "\n\n".join(diff_parts).strip()
    if not combined:
        return True, ""
    docs_block = "\n".join(f"--- {d} ---\n{read(d)[:2000]}" for d in select_docs(task))
    lessons = build_lessons_block(task, "", LESSONS_LEARNED)
    system = (
        "Bạn là Reviewer độc lập cho game Godot 4.8. Kiểm tra thay đổi so với yêu cầu task, GDD và RULES.\n"
        "CHỈ từ chối (approve=false) khi có lỗi THẬT: thiếu/sai yêu cầu task, sai luật GDD, bug logic rõ ràng, "
        "rò rỉ node/signal, phá vỡ tính năng cũ, hoặc vi phạm cấu trúc thư mục/tạo file trùng lặp rác trong RULES.\n"
        "KHÔNG từ chối vì khoảng trắng hay style nhỏ.\n"
        'Chỉ trả về JSON: {"approve": true, "issues": []} hoặc {"approve": false, "issues": ["mô tả lỗi cụ thể cần sửa"]}.'
    )
    user = (
        f"# Task {task['id']}: {task['title']}\n{task.get('description', '')}\n"
        f"# GDD\n{read('GDD.md')[:3000]}\n# RULES\n{read('RULES.md')[:3000]}\n"
        + (f"# Tài liệu liên quan\n{docs_block}\n" if docs_block else "")
        + (f"{lessons}\n" if lessons else "")
        + f"# Thay đổi thực tế\n{combined[:12000]}"
    )
    try:
        data = parse_json(ask("game-lead", system, user))
        approved = bool(data.get("approve", True))
        issues = [str(x).strip() for x in (data.get("issues") or []) if str(x).strip()]
        if not approved and issues:
            return False, "REVIEW_REJECT (Reviewer độc lập yêu cầu sửa):\n- " + "\n- ".join(issues[:6])
        return True, ""
    except (requests.RequestException, KeyError, ValueError, TypeError) as e:
        print("Review độc lập bỏ qua do lỗi tạm:", type(e).__name__, e)
        return True, ""


def run():
    reset_repo()
    with backlog() as tasks:
        task = next((dict(t) for t in tasks if t["status"] == "pending"), None)
    if not task:
        return propose()
    ok, log = quality_gate()
    if not ok:
        return notify(f"Repo đã lỗi TRƯỚC khi làm {task['id']}, dừng lại.\n{log[-1500:]}")
    log, note, made = "", "", []
    last_gate_error = ""
    generated = set()
    for attempt in range(3):
        try:
            note = work(task, log, "game-lead" if attempt == 2 else "game-worker", generated=generated)
        except requests.RequestException as e:  # lỗi mạng/quota: để task lại lần sau
            reset_repo()
            return notify(f"{task['id']}: gateway lỗi ({type(e).__name__}), sẽ thử lại lần sau.")
        except (ValueError, KeyError, TypeError, subprocess.TimeoutExpired) as e:
            reset_repo()
            generated.clear()
            ok, log = False, f"Phản hồi/chỉnh sửa không hợp lệ: {e}"
            continue
        new_made = generate(REPO)
        made.extend(new_made)
        generated.update(new_made)
        ok, log = quality_gate()
        if not ok:
            last_gate_error = log
            continue
        if ENABLE_REVIEW:
            rev_ok, rev_log = review_changes(task)
            if not rev_ok:
                ok, log = False, rev_log
                continue
        break
    if not ok:
        reset_repo()
        set_status(task["id"], "blocked")
        return notify(f"BLOCKED {task['id']} {task['title']}\n{log[-1500:]}")
    git("add", "-A")
    if not git("status", "--porcelain"):
        set_status(task["id"], "blocked")
        return notify(f"{task['id']}: không có thay đổi nào, cần xem lại mô tả.")
    git("commit", "-q", "-m", f"feat({task['id']}): {task['title']}")
    try:
        git("push", "-q", "origin", BRANCH)
    except subprocess.CalledProcessError as e:
        reset_repo()
        return notify(f"{task['id']}: push lỗi, task vẫn pending.\n{e.stderr[-500:]}")
    set_status(task["id"], "done")
    commit_short = git("rev-parse", "--short", "HEAD")
    diff_text = git("show", "--stat", "-p", "HEAD")[:8000]
    try:
        note = ask("game-free", "Tóm tắt thành 3 gạch đầu dòng tiếng Việt.", diff_text)
    except (requests.RequestException, KeyError, ValueError):
        pass
    lesson_msg = ""
    if last_gate_error:
        try:
            proposed_lesson = record_error_and_maybe_propose(last_gate_error, diff_text, DATA, ask, parse_json)
            if proposed_lesson:
                lid, lgroup, ltitle = proposed_lesson
                lesson_msg = f"\nBài học mới chờ duyệt: {lid} [{lgroup}] {ltitle} (/approvelesson {lid})"
        except Exception as e:
            print("Đề xuất bài học lỗi:", type(e).__name__, e)
    photo = capture_screenshot()
    web_msg = ""
    if ENABLE_WEB_EXPORT:
        ok_web, web_info = export_web(commit_short)
        if ok_web and WEB_URL:
            web_msg = f"\nChơi thử Web: {web_info}"
    notify(
        f"XONG {task['id']} {task['title']}\n{status()}\nPlaceholder mới: {len(made)}\n"
        f"Commit {commit_short}\n{note}{lesson_msg}{web_msg}",
        photo=photo,
    )


def status():
    with backlog() as tasks:
        active = [t for t in tasks if t["status"] != "rejected"]
        c = {s: sum(t["status"] == s for t in active) for s in ("done", "pending", "blocked", "proposed")}
    return f"Tiến độ {c['done']}/{len(active)} | chờ {c['pending']} | kẹt {c['blocked']} | đề xuất {c['proposed']}"


TEMPLATE = {
    "project.godot": 'config_version=5\n\n[application]\nconfig/name="Game"\nrun/main_scene="res://scenes/main.tscn"\n',
    "scenes/main.tscn": '[gd_scene format=3]\n\n[node name="Main" type="Node2D"]\n',
    "GDD.md": "# GDD\nViết luật chơi, core loop, điều khiển, 3-5 tính năng MVP.\n",
    "RULES.md": (
        "# RULES — Chuẩn dự án Godot 4.8\n\n"
        "## 1. Cấu trúc thư mục bắt buộc\n"
        "- `scenes/main.tscn`: cảnh gốc (Main).\n"
        "- `scenes/ui/`: HUD, menu, popup, màn hình kết thúc.\n"
        "- `scenes/entities/`: nhân vật, kẻ địch, vật phẩm, đạn.\n"
        "- `scenes/levels/`: các màn chơi / bản đồ.\n"
        "- `scripts/main.gd`, `scripts/ui/`, `scripts/entities/`: mỗi scene `.tscn` đi kèm đúng 1 script `.gd` cùng tên.\n"
        "- `scripts/components/`: component tái sử dụng (HealthComponent, Hitbox, Hurtbox...).\n"
        "- `scripts/systems/`: logic dùng chung (điểm, lưu/tải, âm thanh, quản lý sóng).\n"
        "- `scripts/resources/`: dữ liệu thuần kế thừa `Resource` (`class_name`).\n"
        "- `assets/sprites/`, `assets/audio/`, `assets/models/`: tài nguyên game (khai báo placeholder trong `ASSETS.md`).\n"
        "- `tests/test_<ten>.gd`: unit test (`extends RefCounted`, hàm `test_*()` trả về `true`/`\"\"` khi đạt).\n\n"
        "## 2. Chống rác & Đặt tên\n"
        "- Toàn bộ file và thư mục dùng `snake_case` tiếng Anh không dấu; tên Node và `class_name` dùng `PascalCase`.\n"
        "- Ưu tiên sửa/mở rộng file đã có; chỉ tạo file mới khi là scene, component hoặc system độc lập rõ ràng.\n"
        "- Cấm tạo file trùng chức năng hoặc hậu tố tạm (`_v2`, `_new`, `_old`, `_backup`, `temp_`).\n\n"
        "## 3. Nguyên tắc code Godot 4\n"
        "- Khai báo kiểu tĩnh rõ ràng cho biến, tham số và giá trị trả về (`var hp: int = 100`, `func hit(dmg: int) -> void:`).\n"
        "- Composition over Inheritance: tách hành vi vào component nhỏ thay vì kế thừa nhiều tầng.\n"
        "- Signal Up, Call Down: cha gọi hàm xuống con; con bắn `signal` lên cha. Cấm dùng đường dẫn ngược `get_node(\"../../...\")`.\n"
        "- Dùng `@onready`, Scene Unique Names (`%NodeName`) hoặc `get_node_or_null()`; kiểm tra `is_instance_valid()` với node động.\n"
        "- Dùng API Godot 4 (`await`, `instantiate()`, `@export`, `TileMapLayer`, `signal.connect(Callable)`), không dùng cú pháp Godot 3.\n"
    ),
    "ASSETS.md": "# ASSETS\n",
    "docs/index.md": "# DOCS INDEX\n<!-- Mỗi dòng: - docs/<ten>.md | keys: tu_khoa_1, tu_khoa_2 | Tóm tắt 1 dòng -->\n",
    ".gitignore": ".godot/\n.aider*\n",
}


def init(url):
    subprocess.run(["git", "clone", "-q", url, str(REPO)], check=True)
    if subprocess.run(["git", "-C", str(REPO), "rev-parse", "-q", "--verify", f"origin/{BRANCH}"],
                      capture_output=True).returncode == 0:
        git("checkout", "-q", BRANCH)
    else:
        git("checkout", "-q", "-b", BRANCH)
    for name, body in TEMPLATE.items():
        p = REPO / name
        if not p.exists():
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(body, encoding="utf-8")
    git("add", "-A")
    if git("status", "--porcelain"):
        git("commit", "-q", "-m", "chore: khung dự án")
    git("push", "-q", "-u", "origin", BRANCH)
    print("Đã sẵn sàng. Sửa GDD.md rồi thêm task.")


def get_pending_gdd():
    if not GDD_PENDING.exists():
        return None
    try:
        return json.loads(GDD_PENDING.read_text(encoding="utf-8"))
    except Exception:
        return None


def draft_gdd(idea_text="", feedback=""):
    """Game Director (group/game-lead): phân tích game tham khảo, viết GDD.md + docs/*.md + lộ trình 10-14 task."""
    existing = get_pending_gdd() if feedback else None
    system = (
        "Bạn là Game Director & Tech Lead cho Godot 4.8.\n"
        "Từ ý tưởng ngắn của người dùng, hãy:\n"
        "1. Phân tích 2-3 game nổi tiếng cùng thể loại (nêu rõ học điểm gì về core loop, combat/gameplay feel, progression).\n"
        "2. Viết GDD.md đầy đủ, rõ ràng (Thể loại & màn hình, Game tham khảo & điểm nổi bật, Core Loop, Điều khiển dùng các phím có sẵn ui_left/ui_right/ui_up/ui_down/ui_accept hoặc chuột/chạm, Lộ trình 4 Milestone M1-M4, Phong cách & Asset placeholder).\n"
        "3. Viết 2-3 file thiết kế chi tiết trong docs/ (ví dụ docs/gameplay.md, docs/progression.md, docs/ui_flow.md) kèm `keys` (từ khóa cách nhau dấu phẩy) và `summary` 1 dòng.\n"
        "4. Chia TRỌN BỘ lộ trình từ đầu đến cuối gồm 10-14 task code/scene nhỏ gọn, đi tuần tự M1 -> M4 (mỗi task 1 việc rõ ràng, khả thi trong 1-2 file thuộc scripts/, scenes/, assets/, tests/; KHÔNG tạo task sửa GDD.md hay docs/).\n"
        'Chỉ trả về JSON: {"gdd": "# GDD\\n...", "docs": [{"path": "docs/gameplay.md", "keys": "combat, enemy", "summary": "...", "content": "# ..."}], '
        '"tasks": [{"title": "[M1] ...", "description": "..."}]}.'
    )
    if existing and feedback:
        user = (
            f"# Bản nháp GDD hiện tại\n{existing.get('gdd', '')}\n\n"
            f"# Các file docs hiện tại\n{json.dumps(existing.get('docs', []), ensure_ascii=False)[:4000]}\n\n"
            f"# Danh sách task hiện tại\n{json.dumps(existing.get('tasks', []), ensure_ascii=False)[:4000]}\n\n"
            f"# Yêu cầu chỉnh sửa / bổ sung của người dùng\n{feedback}"
        )
    else:
        ps_block = ""
        try:
            _, ps_block = fetch_playstore_reviews(idea_text, max_apps=2, reviews_per_app=16)
        except Exception as e:
            print("Bỏ qua cào review CH Play khi soạn GDD:", type(e).__name__, e)
        user = f"# Ý tưởng game của người dùng\n{idea_text}"
        if ps_block:
            user += (
                "\n\n# Review thực tế từ người chơi trên CH Play của các game tương tự "
                "(hãy tận dụng điểm khen và khắc phục triệt để các điểm bị chê trong GDD & lộ trình task):\n"
                + ps_block[:6000]
            )
    data = parse_json(ask("game-lead", system, user))
    gdd_md = str(data.get("gdd") or "").strip()
    docs = []
    for d in (data.get("docs") or [])[:4]:
        if not isinstance(d, dict):
            continue
        p = str(d.get("path", "")).strip().replace("\\", "/")
        if not p.startswith("docs/") or not p.endswith(".md") or ".." in p or p == "docs/index.md":
            continue
        content = str(d.get("content", "")).strip()
        if content:
            docs.append({
                "path": p,
                "keys": str(d.get("keys", Path(p).stem)).strip(),
                "summary": str(d.get("summary", Path(p).stem)).strip(),
                "content": content,
            })
    tasks = [
        {"title": str(t["title"]).strip(), "description": str(t.get("description", "")).strip()}
        for t in (data.get("tasks") or [])[:15]
        if isinstance(t, dict) and str(t.get("title", "")).strip()
    ]
    if not gdd_md or not tasks:
        raise ValueError("Model chưa trả về đầy đủ GDD và lộ trình task.")
    DATA.mkdir(parents=True, exist_ok=True)
    tmp = GDD_PENDING.with_suffix(".tmp")
    tmp.write_text(
        json.dumps({"gdd": gdd_md, "docs": docs, "tasks": tasks}, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    tmp.replace(GDD_PENDING)
    return gdd_md, docs, tasks


def approve_gdd():
    """Ghi GDD.md + docs/*.md + docs/index.md vào repo game, push auto-dev và nạp toàn bộ lộ trình vào hàng đợi."""
    draft = get_pending_gdd()
    if not draft:
        return False, "Không có bản nháp GDD nào đang chờ duyệt.", []
    reset_repo()
    (REPO / "GDD.md").write_text(draft["gdd"].rstrip() + "\n", encoding="utf-8")
    docs = draft.get("docs") or []
    docs_dir = REPO / "docs"
    docs_dir.mkdir(parents=True, exist_ok=True)
    idx_lines = [
        "# DOCS INDEX",
        "<!-- Mỗi dòng: - docs/<ten>.md | keys: tu_khoa_1, tu_khoa_2 | Tóm tắt 1 dòng -->",
    ]
    for d in docs:
        target = (REPO / d["path"]).resolve()
        if not target.is_relative_to(docs_dir.resolve()):
            continue
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(d["content"].rstrip() + "\n", encoding="utf-8")
        idx_lines.append(f"- {d['path']} | keys: {d['keys']} | {d['summary']}")
    (docs_dir / "index.md").write_text("\n".join(idx_lines) + "\n", encoding="utf-8")
    git("add", "GDD.md", "docs")
    if git("status", "--porcelain"):
        git("commit", "-q", "-m", "docs: cập nhật GDD.md và tài liệu thiết kế từ ý tưởng đã duyệt")
        git("push", "-q", "origin", BRANCH)
    ids = [add_task(t["title"], [], "pending", t.get("description", "")) for t in draft.get("tasks", [])]
    GDD_PENDING.unlink(missing_ok=True)
    return True, f"Đã lưu GDD.md + {len(docs)} file docs/ lên nhánh {BRANCH} và nạp {len(ids)} task vào hàng đợi ({ids[0]}..{ids[-1]}).", ids


def run_autopilot():
    """Chạy nối tiếp toàn bộ task pending trong hàng đợi cho tới khi hết hoặc bị tạm dừng/blocked."""
    DATA.mkdir(parents=True, exist_ok=True)
    while AUTOPILOT_FLAG.exists():
        with backlog() as tasks:
            nxt = next((dict(t) for t in tasks if t["status"] == "pending"), None)
        if not nxt:
            notify("🏁 Đã hoàn thành toàn bộ hàng đợi! Bấm 💡 Ý tưởng mới hoặc ➕ Thêm vào hàng đợi nếu muốn làm tiếp.")
            return
        tid = nxt["id"]
        try:
            run()
        except Exception as e:
            notify(f"⏸️ Autopilot dừng do lỗi hệ thống ở {tid}: {type(e).__name__}: {str(e)[:400]}")
            AUTOPILOT_FLAG.unlink(missing_ok=True)
            raise
        with backlog() as tasks:
            cur = next((t for t in tasks if t["id"] == tid), None)
        if cur and cur["status"] == "blocked":
            AUTOPILOT_FLAG.unlink(missing_ok=True)
            notify(f"⏸️ Autopilot đã tự tạm dừng vì {tid} bị blocked. Xem lỗi để duyệt lại hoặc bỏ qua rồi bật lại 🚀 Autopilot.")
            return
        if cur and cur["status"] == "pending":
            # Gateway lỗi tạm thời: đợi 60s rồi thử lại nếu vẫn bật autopilot
            for _ in range(30):
                if not AUTOPILOT_FLAG.exists():
                    return
                time.sleep(2)
            continue
        # Nghỉ 20s giữa 2 task để tránh rate limit
        for _ in range(10):
            if not AUTOPILOT_FLAG.exists():
                return
            time.sleep(2)


def discard_gdd():
    if GDD_PENDING.exists():
        GDD_PENDING.unlink(missing_ok=True)
        return True
    return False


def analyze_playstore(query):
    """Cào review thật trên CH Play và tổng hợp điểm cần cải tiến về Gameplay, Đồ họa, Giao diện (UI)."""
    apps, raw_reviews = fetch_playstore_reviews(query, max_apps=3, reviews_per_app=20)
    if not raw_reviews:
        raise ValueError(f"Không tìm thấy game/review phù hợp trên CH Play cho: {query}")
    system = (
        "Bạn là Game Product Analyst chuyên phân tích review người chơi trên Google Play (CH Play).\n"
        "Dựa trên các review thật bên dưới, hãy tổng hợp ngắn gọn, thực chiến bằng tiếng Việt thành 4 phần:\n"
        "- gameplay: 3-4 điểm cần cải tiến/lưu ý về gameplay, cân bằng, điều khiển\n"
        "- graphics: 2-3 điểm cần cải tiến/lưu ý về đồ họa, hiệu ứng, hình ảnh\n"
        "- ui: 2-3 điểm cần cải tiến/lưu ý về giao diện, HUD, nút bấm, menu\n"
        "- tasks: 3-5 task cải tiến cụ thể, nhỏ gọn có thể code trực tiếp trong Godot 4.8.\n"
        'Chỉ trả về JSON: {"summary": "tóm tắt 1-2 câu", "gameplay": ["..."], "graphics": ["..."], "ui": ["..."], '
        '"tasks": [{"title": "...", "description": "..."}]}.'
    )
    user = f"# Từ khóa / Game: {query}\n\n# Review thật từ CH Play\n{raw_reviews[:10000]}"
    data = parse_json(ask("game-lead", system, user))
    report = {
        "query": query,
        "apps": [{"appId": a["appId"], "title": a["title"], "score": a.get("score")} for a in apps],
        "summary": str(data.get("summary") or "").strip(),
        "gameplay": [str(x).strip() for x in (data.get("gameplay") or []) if str(x).strip()][:5],
        "graphics": [str(x).strip() for x in (data.get("graphics") or []) if str(x).strip()][:4],
        "ui": [str(x).strip() for x in (data.get("ui") or []) if str(x).strip()][:4],
        "tasks": [
            {"title": str(t["title"]).strip(), "description": str(t.get("description", "")).strip()}
            for t in (data.get("tasks") or [])[:5]
            if isinstance(t, dict) and str(t.get("title", "")).strip()
        ],
    }
    DATA.mkdir(parents=True, exist_ok=True)
    tmp = PLAYSTORE_REPORT.with_suffix(".tmp")
    tmp.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(PLAYSTORE_REPORT)
    return report


def get_playstore_report():
    if not PLAYSTORE_REPORT.exists():
        return None
    try:
        return json.loads(PLAYSTORE_REPORT.read_text(encoding="utf-8"))
    except Exception:
        return None


def improve_from_playstore(focus_area):
    """Tự đọc GDD hiện tại, tự lên CH Play đọc review game cùng thể loại, tổng hợp đúng chỗ user muốn cải tiến và tự đẩy task vào hàng đợi."""
    gdd = read("GDD.md", 3000)
    # Nhờ game-free rút 1 cụm từ khóa ngắn (tiếng Anh/Việt) để tìm đúng game cùng thể loại trên CH Play
    query = focus_area
    if gdd.strip():
        try:
            kw = ask(
                "game-free",
                "Từ bản GDD dưới đây, trả về DUY NHẤT 1 cụm từ khóa tìm kiếm ngắn (3-5 từ) trên Google Play để tìm game cùng thể loại. Không giải thích.",
                gdd[:1500],
            ).strip().splitlines()[0].strip('"\' ')
            if kw:
                query = kw
        except Exception:
            pass
    apps, raw_reviews = [], ""
    try:
        apps, raw_reviews = fetch_playstore_reviews(query, max_apps=3, reviews_per_app=20)
    except Exception as e:
        print("Cào CH Play lỗi tạm:", type(e).__name__, e)

    system = (
        "Bạn là Game Product Director cho Godot 4.8.\n"
        "Người dùng muốn cải tiến một mảng cụ thể của game hiện tại. Dựa vào GDD hiện tại, yêu cầu của người dùng "
        "và review thực tế từ người chơi trên CH Play của các game cùng thể loại (nếu có), hãy:\n"
        "1. Tổng hợp ngắn gọn 3-5 điểm cải tiến quan trọng nhất tập trung đúng vào chỗ người dùng yêu cầu.\n"
        "2. Tự tạo 2-4 task code/scene cụ thể, nhỏ gọn (chỉ trong scripts/, scenes/, assets/, tests/) để xưởng thực hiện ngay.\n"
        'Chỉ trả về JSON: {"summary": "tóm tắt 1-2 câu", "points": ["..."], "tasks": [{"title": "...", "description": "..."}]}.'
    )
    user = (
        f"# GDD game hiện tại\n{gdd}\n\n"
        f"# Người dùng muốn cải tiến ở đâu\n{focus_area}\n\n"
        + (f"# Review thật trên CH Play (từ khóa: {query})\n{raw_reviews[:9000]}" if raw_reviews else "# (Không lấy được review CH Play, hãy phân tích dựa trên GDD và kinh nghiệm thể loại)")
    )
    data = parse_json(ask("game-lead", system, user))
    points = [str(x).strip() for x in (data.get("points") or []) if str(x).strip()][:5]
    raw_tasks = [
        {"title": str(t["title"]).strip(), "description": str(t.get("description", "")).strip()}
        for t in (data.get("tasks") or [])[:4]
        if isinstance(t, dict) and str(t.get("title", "")).strip()
    ]
    if not raw_tasks:
        raise ValueError("Chưa tạo được task cải tiến nào.")
    ids = [add_task(t["title"], [], "pending", t.get("description", "")) for t in raw_tasks]
    return {
        "query": query,
        "apps": [{"title": a["title"], "score": a.get("score")} for a in apps],
        "summary": str(data.get("summary") or "").strip(),
        "points": points,
        "tasks": raw_tasks,
        "ids": ids,
    }


def queue_playstore_tasks():
    """Đưa các task cải tiến từ báo cáo CH Play gần nhất vào hàng đợi backlog."""
    rep = get_playstore_report()
    if not rep or not rep.get("tasks"):
        return False, "Chưa có báo cáo CH Play hoặc không có task cải tiến nào.", []
    ids = [add_task(t["title"], [], "pending", t.get("description", "")) for t in rep["tasks"]]
    return True, f"Đã nạp {len(ids)} task cải tiến từ review CH Play vào hàng đợi: {', '.join(ids)}", ids


def sync_factory_repo(commit_msg=None):
    """Đồng bộ LESSONS_LEARNED.md và mã nguồn xưởng với repo game-factory."""
    if not (APP / ".git").exists():
        return False, "Thư mục xưởng chưa nối git."

    def _app_git(*args):
        return subprocess.run(
            ["git", "-C", str(APP), *args],
            check=True, text=True, capture_output=True, timeout=120,
        ).stdout.strip()

    branch = os.environ.get("GF_FACTORY_BRANCH", "main").strip() or "main"
    pushed = False
    try:
        if _app_git("status", "--porcelain", "--", "LESSONS_LEARNED.md"):
            _app_git("add", "LESSONS_LEARNED.md")
            _app_git("commit", "-q", "-m", commit_msg or "chore: cập nhật LESSONS_LEARNED.md")
        _app_git("pull", "--rebase", "--autostash", "-q", "origin", branch)
        ahead = _app_git("rev-list", "--count", f"origin/{branch}..HEAD")
        if int(ahead or 0) > 0:
            _app_git("push", "-q", "origin", branch)
            pushed = True
        head = _app_git("rev-parse", "--short", "HEAD")
        action = "đã đẩy cập nhật mới lên GitHub" if pushed else "đã đồng bộ mới nhất từ GitHub"
        return True, f"Factory repo ({branch}@{head}): {action}."
    except subprocess.CalledProcessError as e:
        err = (e.stderr or e.stdout or str(e)).strip()[-400:]
        return False, f"Đồng bộ factory repo lỗi: {err}"


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else "run"
    if cmd == "init":
        init(sys.argv[2])
    elif cmd == "status":
        print(status())
    elif cmd == "lint":
        print(lint_docs())
    elif cmd == "web":
        ok, info = export_web()
        print(info)
        sys.exit(0 if ok else 1)
    elif cmd == "backup":
        zp, cnt, r2k = backup_now()
        print(f"Đã nén {cnt} file -> {zp}" + (f" | R2: {r2k}" if r2k else ""))
    elif cmd == "restore":
        ok, msg = restore_now()
        print(msg)
        sys.exit(0 if ok else 1)
    elif cmd == "sync-assets":
        _, _, msg = sync_assets_now()
        print(msg)
    elif cmd == "sync-factory":
        ok, msg = sync_factory_repo()
        print(msg)
        sys.exit(0 if ok else 1)
    elif cmd == "autopilot":
        run_autopilot()
    else:
        try:
            run()
        except Exception as e:  # cron không ai xem: phải báo về Telegram
            notify(f"Orchestrator lỗi: {type(e).__name__}: {str(e)[:500]}")
            raise
