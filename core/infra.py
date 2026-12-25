"""Hạ tầng dùng chung: Git workspace, bảo mật đường dẫn, gọi Magpie LLM, gửi Telegram, đồng bộ repo xưởng."""
import json
import os
import subprocess
from pathlib import Path

import requests

from core.config import ALLOWED, APP, BRANCH, CC0_DIR, DATA, GATEWAY, REPO
from core.r2_sync import (
    is_configured as r2_configured,
    make_backup_zip,
    restore_backup,
    sync_assets,
    upload_backup,
)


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
        requests.post(
            f"https://api.telegram.org/bot{token}/sendMessage",
            json={"chat_id": chat, "text": text[:4000]},
            timeout=20,
        )
    except requests.RequestException as e:
        print("Telegram lỗi:", type(e).__name__)


def ask(group, system, user):
    r = requests.post(
        f"{GATEWAY}/chat/completions",
        timeout=600,
        headers={"Authorization": f"Bearer {os.environ.get('MAGPIE_GATEWAY_KEY', 'magpie')}"},
        json={
            "model": f"group/{group}",
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": user},
            ],
        },
    )
    r.raise_for_status()
    return r.json()["choices"][0]["message"]["content"]


def _json_balanced_end(text, start):
    """Quét từ dấu { đầu tiên, đếm độ sâu ngoặc có tôn trọng chuỗi/escape bên
    trong, trả về vị trí dấu } đóng khớp (hoặc -1 nếu không cân bằng). Thay cho
    regex non-greedy cũ, vốn cắt cụt ngay tại dấu } lồng nhau đầu tiên gặp phải."""
    depth, in_str, esc = 0, False, False
    for i in range(start, len(text)):
        ch = text[i]
        if esc:
            esc = False
            continue
        if ch == "\\" and in_str:
            esc = True
            continue
        if ch == '"':
            in_str = not in_str
            continue
        if in_str:
            continue
        if ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                return i
    return -1


def parse_json(text):
    start = text.find("{")
    if start < 0:
        raise ValueError("Model không trả về JSON")
    end = _json_balanced_end(text, start)
    if end < 0:
        raise ValueError("Model không trả về JSON hợp lệ (ngoặc không cân bằng)")
    return json.loads(text[start:end + 1])


def git(*args):
    return subprocess.run(
        ["git", "-C", str(REPO), *args],
        check=True, capture_output=True, text=True, timeout=300,
    ).stdout.strip()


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


def safe_path(rel):
    parts = Path(rel).parts
    if (
        len(parts) < 2
        or parts[0] not in ALLOWED
        or ".." in parts
        or parts[-1].startswith(".")
        or Path(rel).suffix not in ALLOWED[parts[0]]
    ):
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
