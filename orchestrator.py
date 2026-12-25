"""Entrypoint CLI và vòng lặp điều phối chính của Xưởng Game Tự Động.
Lệnh: init <git-url> | run | autopilot | status | lint | web | android | backup | restore | sync-assets | sync-factory
"""
import subprocess
import sys
import time

import requests

from core.asset_generator import generate
from core.config import (
    APP,
    AUTOPILOT_FLAG,
    BRANCH,
    DATA,
    ENABLE_ANDROID_EXPORT,
    ENABLE_REVIEW,
    ENABLE_WEB_EXPORT,
    LAST_TESTED_COMMIT,
    LESSONS_LEARNED,
    LESSONS_LOCK,
    LESSONS_PENDING,
    REPO,
    TEMPLATE,
    WEB_URL,
)
from core.docs_wiki import lint_docs
from core.game_director import (
    analyze_playstore,
    approve_gdd,
    approve_improve,
    discard_gdd,
    discard_improve,
    draft_gdd,
    get_pending_gdd,
    get_pending_improve,
    get_playstore_report,
    improve_from_playstore,
    queue_playstore_tasks,
)
from core.godot_sandbox import capture_screenshot, export_android, export_web, quality_gate
from core.infra import (
    ask,
    backup_now,
    git,
    notify,
    parse_json,
    reset_repo,
    restore_now,
    sync_assets_now,
    sync_factory_repo,
)
from core.lessons import (
    approve_pending,
    list_pending,
    record_error_and_maybe_propose,
    reject_pending,
)
from core.state import add_task, backlog, set_status, status
from core.worker import propose, review_changes, work


def init(url):
    subprocess.run(["git", "clone", "-q", url, str(REPO)], check=True)
    if subprocess.run(
        ["git", "-C", str(REPO), "rev-parse", "-q", "--verify", f"origin/{BRANCH}"],
        capture_output=True,
    ).returncode == 0:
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


def run():
    reset_repo()
    with backlog() as tasks:
        task = next((dict(t) for t in tasks if t["status"] == "pending"), None)
        if task:
            # Claim ngay trong cùng transaction backlog(): tránh 2 lần gọi run()
            # song song (cron + autopilot, hoặc bot tự phục hồi sau restart) lấy
            # trùng 1 task rồi commit/push chồng lên nhau.
            for t in tasks:
                if t["id"] == task["id"]:
                    t["status"] = "in_progress"
    if not task:
        return propose()
    ok, log = quality_gate()
    if not ok:
        set_status(task["id"], "pending")
        return notify(f"Repo đã lỗi TRƯỚC khi làm {task['id']}, dừng lại.\n{log[-1500:]}")
    log, note, made = "", "", []
    last_gate_error = ""
    generated = set()
    for attempt in range(3):
        try:
            note = work(task, log, "game-lead" if attempt == 2 else "game-worker", generated=generated)
        except requests.RequestException as e:
            reset_repo()
            set_status(task["id"], "pending")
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
        set_status(task["id"], "pending")
        return notify(f"{task['id']}: push lỗi, task vẫn pending.\n{e.stderr[-500:]}")
    set_status(task["id"], "done")
    commit_full = git("rev-parse", "HEAD")
    commit_short = commit_full[:7]
    DATA.mkdir(parents=True, exist_ok=True)
    LAST_TESTED_COMMIT.write_text(commit_full, encoding="utf-8")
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
    android_msg = ""
    if ENABLE_ANDROID_EXPORT:
        ok_android, android_info = export_android(commit_short)
        if ok_android and WEB_URL:
            android_msg = f"\nCài Android: {android_info}"
    notify(
        f"XONG {task['id']} {task['title']}\n{status()}\nPlaceholder mới: {len(made)}\n"
        f"Commit {commit_short}\n{note}{lesson_msg}{web_msg}{android_msg}",
        photo=photo,
    )


def test_and_preview(only_if_new=False):
    """Kéo nhánh auto-dev, chạy Godot Quality Gate + unit test, chụp ảnh, export Web và gửi Telegram."""
    if not (REPO / ".git").exists():
        return False, "Chưa init repo game trong workspace."
    if only_if_new:
        remote = git("ls-remote", "origin", f"refs/heads/{BRANCH}")
        remote_sha = remote.split()[0] if remote else ""
        last_sha = LAST_TESTED_COMMIT.read_text(encoding="utf-8").strip() if LAST_TESTED_COMMIT.exists() else ""
        if not remote_sha or remote_sha == last_sha:
            return True, "Không có commit mới."
    reset_repo()
    commit_full = git("rev-parse", "HEAD")
    commit_short = commit_full[:7]
    subject = git("log", "-1", "--pretty=%s")
    DATA.mkdir(parents=True, exist_ok=True)
    LAST_TESTED_COMMIT.write_text(commit_full, encoding="utf-8")

    generate(REPO)
    ok, log = quality_gate()
    if not ok:
        msg = f"❌ TEST FAIL ({commit_short}) {subject}\n{log[-1500:]}"
        notify(msg)
        return False, msg

    photo = capture_screenshot()
    web_msg = ""
    if ENABLE_WEB_EXPORT:
        ok_web, web_info = export_web(commit_short)
        if ok_web and WEB_URL:
            web_msg = f"\n🎮 Chơi thử Web: {web_info}"
    android_msg = ""
    if ENABLE_ANDROID_EXPORT:
        ok_android, android_info = export_android(commit_short)
        if ok_android and WEB_URL:
            android_msg = f"\n📱 Cài Android: {android_info}"
    msg = f"✅ TEST PASS ({commit_short}) {subject}{web_msg}{android_msg}"
    notify(msg, photo=photo)
    return True, msg


def run_autopilot():
    """Chạy nối tiếp toàn bộ task pending trong hàng đợi cho tới khi hết hoặc bị tạm dừng/blocked."""
    DATA.mkdir(parents=True, exist_ok=True)
    while AUTOPILOT_FLAG.exists():
        with backlog() as tasks:
            nxt = next((dict(t) for t in tasks if t["status"] == "pending"), None)
        if not nxt:
            notify("🏁 Đã hoàn thành toàn bộ hàng đợi! Bấm 💡 Ý tưởng mới hoặc ✨ Cải tiến game nếu muốn làm tiếp.")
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
            for _ in range(30):
                if not AUTOPILOT_FLAG.exists():
                    return
                time.sleep(2)
            continue
        for _ in range(10):
            if not AUTOPILOT_FLAG.exists():
                return
            time.sleep(2)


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
    elif cmd == "android":
        ok, info = export_android()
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
    elif cmd == "test":
        ok, msg = test_and_preview(only_if_new=("--if-changed" in sys.argv[2:]))
        if msg != "Không có commit mới.":
            print(msg)
        sys.exit(0 if ok else 1)
    elif cmd == "autopilot":
        run_autopilot()
    else:
        try:
            run()
        except Exception as e:
            notify(f"Orchestrator lỗi: {type(e).__name__}: {str(e)[:500]}")
            raise
