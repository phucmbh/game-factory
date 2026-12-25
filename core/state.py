"""Quản lý hàng đợi backlog.json dùng chung giữa orchestrator và Telegram bot (có khóa flock)."""
import fcntl
import json
from contextlib import contextmanager

from core.config import BACKLOG, DATA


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
        tasks.append({
            "id": tid,
            "title": title,
            "description": description,
            "files": list(files),
            "status": status,
        })
    return tid


def set_status(tid, status):
    with backlog() as tasks:
        for t in tasks:
            if t["id"] == tid:
                t["status"] = status
                return True
    return False


def status():
    with backlog() as tasks:
        active = [t for t in tasks if t["status"] != "rejected"]
        c = {s: sum(t["status"] == s for t in active) for s in ("done", "pending", "in_progress", "blocked", "proposed")}
    extra = f" | đang làm {c['in_progress']}" if c["in_progress"] else ""
    return f"Tiến độ {c['done']}/{len(active)} | chờ {c['pending']}{extra} | kẹt {c['blocked']} | đề xuất {c['proposed']}"
