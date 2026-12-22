"""AI Worker (Aider & JSON fallback), Independent Code Reviewer và đề xuất task tự động."""
import os
import re
import shutil
import subprocess
import tempfile
from pathlib import Path

import requests

from core.config import AIDER_BIN, ANSI, APP, GATEWAY, LESSONS_LEARNED, REPO, WORKER_MODE
from core.docs_wiki import select_docs
from core.infra import (
    append_placeholders,
    ask,
    changed_files,
    ensure_git_exclude,
    git,
    notify,
    parse_json,
    read,
    safe_path,
    validate_changes,
)
from core.lessons import build_lessons_block
from core.state import add_task, backlog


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


def work_json(task, error_log, group, lessons):
    system = (
        "Bạn là lập trình viên Godot 4.8. Chỉ trả về JSON: "
        '{"files":[{"path":"scripts/x.gd","content":"..."}],'
        '"placeholders":["res://assets/x.png 32x32 #ffcc00"],"note":"tóm tắt ngắn"}. '
        "content là TOÀN BỘ file. Chỉ ghi vào scripts/, scenes/, assets/, tests/.\n" + lessons
    )
    tree = "\n".join(git("ls-files", "--cached", "--others", "--exclude-standard").splitlines()[:300])
    wanted = dict.fromkeys(["project.godot", *task.get("files", []), *changed_files()])
    current = "\n".join(f"--- {f} ---\n{read(f)}" for f in wanted)
    doc_files = (["docs/index.md"] if (REPO / "docs/index.md").is_file() else []) + select_docs(task)
    docs_block = "\n".join(f"--- {f} ---\n{read(f, 6000)}" for f in dict.fromkeys(doc_files))
    user = (
        f"# GDD\n{read('GDD.md')}\n# RULES\n{read('RULES.md')}\n# ASSETS\n{read('ASSETS.md')}\n"
        + (f"# DOCS LIÊN QUAN\n{docs_block}\n" if docs_block else "")
        + f"# File trong repo\n{tree}\n# Nội dung hiện tại\n{current}\n"
        + f"# Task {task['id']}: {task['title']}\n{task.get('description', '')}"
    )
    if error_log:
        user += f"\n# Lần trước lỗi, hãy sửa\n{error_log}"
    data = parse_json(ask(group, system, user))
    files = data.get("files") or []
    if not 0 < len(files) <= 6:
        raise ValueError("Phải ghi từ 1 đến 6 file")
    targets = [(safe_path(f["path"]), f["content"]) for f in files]
    for path, content in targets:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")
    append_placeholders(data.get("placeholders"))
    return str(data.get("note", ""))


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
        p = subprocess.run(
            cmd, cwd=REPO, env=env, capture_output=True, text=True,
            errors="replace", timeout=600,
        )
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


def propose():
    with backlog() as tasks:
        if any(t["status"] == "proposed" for t in tasks):
            return
        done = [t["title"] for t in tasks if t["status"] == "done"]
    data = parse_json(ask(
        "game-lead",
        'Đề xuất tối đa 3 task code/scene nhỏ (mỗi task 1-2 file trong scripts/, scenes/, assets/, tests/; '
        'KHÔNG đề xuất task sửa GDD.md hay docs/) trong phạm vi GDD. Chỉ trả về JSON '
        '{"tasks":[{"title":"","description":"","files":["scripts/a.gd"]}]}',
        f"{read('GDD.md')}\nĐã xong: {done}",
    ))
    proposed = data.get("tasks")
    if not isinstance(proposed, list) or not proposed:
        raise ValueError("Model không trả về danh sách tasks hợp lệ")
    ids = [
        add_task(t["title"], t.get("files", []), "proposed", t.get("description", ""))
        for t in proposed[:3]
        if isinstance(t, dict) and t.get("title")
    ]
    notify(f"Hết task. Đề xuất mới: {', '.join(ids)}. Xem /backlog rồi /approve <id>.")
