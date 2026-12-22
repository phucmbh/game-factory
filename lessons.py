"""Chọn đúng bài học cho từng task và quản lý vòng lặp tự học có duyệt."""
import fcntl
import hashlib
import json
import re
from pathlib import Path

GROUPS = {"CORE", "GDScript", "UI", "Scene"}
GROUP_PREFIX = {"CORE": "C", "GDScript": "G", "UI": "U", "Scene": "S"}
MAX_CORE = 3
REPEAT_THRESHOLD = 2
HEADER = re.compile(r"^## \[(\w+)\] ([\w-]+) \| (.+)$")
UI_WORDS = re.compile(r"\b(ui|hud|menu|button|label|popup|panel|nút|giao diện)\b", re.I)
ERROR_TAGS = ("SCRIPT ERROR", "Parse Error", "ERROR:", "Failed to load", "GATE_FAIL", "Invalid ")


def load_lessons(path="LESSONS_LEARNED.md"):
    if not Path(path).exists():
        return []
    lessons, cur = [], None
    text = re.sub(r"<!--.*?-->", "", Path(path).read_text(encoding="utf-8"), flags=re.S)
    for line in text.splitlines():
        m = HEADER.match(line)
        if m:
            group, lid, title = m.groups()
            if group not in GROUPS:
                raise ValueError(f"{lid}: nhóm lạ '{group}'")
            cur = {"group": group, "id": lid, "title": title, "keys": [], "body": []}
            lessons.append(cur)
        elif cur and line.startswith("keys:"):
            cur["keys"] = [k.strip().lower() for k in line[5:].split(",") if k.strip()]
        elif cur and line.strip():
            cur["body"].append(line.strip())
    return lessons


def task_groups(task):
    """Ưu tiên task["tags"]; không có thì suy ra từ tên file và mô tả."""
    if task.get("tags"):
        matched = set(task["tags"]) & GROUPS
        if matched:
            return matched
    files = task.get("files", [])
    text = f'{task.get("title", "")} {" ".join(files)}'.replace("_", " ").replace("/", " ")
    groups = set()
    if any(f.endswith(".gd") for f in files):
        groups.add("GDScript")
    if any(f.endswith(".tscn") for f in files):
        groups.add("Scene")
    if UI_WORDS.search(text):
        groups.add("UI")
    return groups or {"GDScript", "Scene"}


def select(lessons, task, error_log="", limit=6):
    groups = task_groups(task)
    context = f'{task.get("title", "")} {task.get("description", "")}'.lower()
    log = error_log.lower()

    def score(l):
        # Khớp log lỗi nặng hơn khớp mô tả task
        return sum(3 * (k in log) + (k in context) for k in l["keys"])

    core = [l for l in lessons if l["group"] == "CORE"]
    # Bài khớp log lỗi được lấy kể cả khi khác nhóm
    rest = [l for l in lessons if l["group"] != "CORE"
            and (l["group"] in groups or any(k in log for k in l["keys"] if len(k) > 3))]
    rest.sort(key=score, reverse=True)
    return core + rest[:max(0, limit - len(core))]


def build_lessons_block(task, error_log="", path="LESSONS_LEARNED.md"):
    chosen = select(load_lessons(path), task, error_log)
    if not chosen:
        return ""
    lines = [f'- {l["id"]} {l["title"]}: {" ".join(l["body"])}' for l in chosen]
    return "BÀI HỌC BẮT BUỘC TUÂN THỦ:\n" + "\n".join(lines)


def format_lesson(group, lid, title, keys, body):
    key_str = ", ".join(k.strip() for k in keys if k and k.strip())
    rule = " ".join(body) if isinstance(body, list) else str(body).strip()
    return f"## [{group}] {lid} | {title.strip()}\nkeys: {key_str}\n{rule}\n"


def render_lessons(lessons, header="# LESSONS_PENDING\n\n"):
    blocks = [format_lesson(l["group"], l["id"], l["title"], l["keys"], l["body"]) for l in lessons]
    return header + "\n".join(blocks)


def extract_error_signature(error_log):
    """Lấy dòng lỗi cốt lõi của Godot (chuẩn hóa số dòng và đường dẫn tạm)."""
    for line in error_log.splitlines():
        clean = line.strip()
        if any(tag in clean for tag in ERROR_TAGS):
            norm = re.sub(r"/var/lib/gf-sandbox/[^/\s]+/", "<box>/", clean)
            norm = re.sub(r":\d+", ":<N>", norm)
            return norm[:180]
    first = next((l.strip() for l in error_log.splitlines() if l.strip()), "unknown_error")
    return first[:180]


def _next_id(learned, group):
    prefix = GROUP_PREFIX[group]
    nums = [int(m.group(1)) for l in learned if l["group"] == group
            for m in [re.match(rf"^{prefix}(\d+)$", l["id"])] if m]
    return f"{prefix}{max(nums or [0]) + 1:03d}"


def record_error_and_maybe_propose(error_log, diff_text, data_dir, ask_fn, parse_json_fn):
    """Đếm lỗi lặp >= 2 lần khi FAIL->PASS rồi đề xuất vào LESSONS_PENDING.md."""
    data_dir = Path(data_dir)
    data_dir.mkdir(parents=True, exist_ok=True)
    counts_path = data_dir / "error_counts.json"
    pending_path = data_dir / "LESSONS_PENDING.md"
    lock_path = data_dir / "lessons.lock"

    sig = extract_error_signature(error_log)
    sig_hash = hashlib.md5(sig.encode("utf-8")).hexdigest()[:6].upper()
    lid = f"P{sig_hash}"

    with open(lock_path, "w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        counts = json.loads(counts_path.read_text(encoding="utf-8")) if counts_path.exists() else {}
        entry = counts.get(sig_hash, {"sig": sig, "count": 0, "proposed": False})
        entry["count"] += 1
        counts[sig_hash] = entry

        if entry["count"] < REPEAT_THRESHOLD or entry["proposed"]:
            tmp = counts_path.with_suffix(".tmp")
            tmp.write_text(json.dumps(counts, ensure_ascii=False, indent=2), encoding="utf-8")
            tmp.replace(counts_path)
            return None

        system = (
            "Bạn rút kinh nghiệm sửa lỗi Godot 4.8. Chỉ trả về JSON: "
            '{"group":"GDScript","title":"tiêu đề ngắn","keys":["đoạn lỗi Godot chính xác 1","từ khóa 2"],"rule":"1 câu quy tắc sửa lỗi"}. '
            "group chỉ được chọn 1 trong: CORE, GDScript, UI, Scene (ưu tiên GDScript/UI/Scene, chỉ chọn CORE nếu áp dụng mọi file)."
        )
        user = f"LỖI LẶP {entry['count']} LẦN:\n{sig}\n\nLOG LỖI:\n{error_log[:1200]}\n\nDIFF ĐÃ SỬA PASS:\n{diff_text[:2000]}"
        data = parse_json_fn(ask_fn("game-free", system, user))
        group = data.get("group", "GDScript")
        if group not in GROUPS:
            group = "GDScript"
        title = str(data.get("title", "")).strip() or "Tránh lỗi Godot lặp lại"
        keys = [str(k).strip() for k in (data.get("keys") or []) if str(k).strip()]
        if not keys:
            keys = [sig[:60]]
        rule = str(data.get("rule", "")).strip()
        if not rule:
            return None

        pending = load_lessons(pending_path)
        if not any(l["id"] == lid for l in pending):
            pending.append({"group": group, "id": lid, "title": title, "keys": keys, "body": [rule]})
            tmp_p = pending_path.with_suffix(".tmp")
            tmp_p.write_text(render_lessons(pending), encoding="utf-8")
            tmp_p.replace(pending_path)

        entry["proposed"] = True
        counts[sig_hash] = entry
        tmp = counts_path.with_suffix(".tmp")
        tmp.write_text(json.dumps(counts, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(counts_path)
        return lid, group, title


def list_pending(pending_path):
    return load_lessons(pending_path)


def approve_pending(lid, pending_path, learned_path, lock_path):
    lid = lid.strip().upper()
    pending_path, learned_path, lock_path = Path(pending_path), Path(learned_path), Path(lock_path)
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    with open(lock_path, "w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        pending = load_lessons(pending_path)
        target = next((l for l in pending if l["id"].upper() == lid), None)
        if not target:
            return False, f"Không tìm thấy bài học chờ duyệt {lid}."
        learned = load_lessons(learned_path)
        if target["group"] == "CORE" and sum(l["group"] == "CORE" for l in learned) >= MAX_CORE:
            return False, f"Nhóm CORE đã đủ tối đa {MAX_CORE} bài. Hãy bớt bài CORE cũ trong LESSONS_LEARNED.md trước."

        new_id = _next_id(learned, target["group"])
        block = format_lesson(target["group"], new_id, target["title"], target["keys"], target["body"])
        existing = learned_path.read_text(encoding="utf-8") if learned_path.exists() else "# LESSONS_LEARNED\n"
        sep = "\n" if existing.endswith("\n") else "\n\n"
        tmp_l = learned_path.with_suffix(".tmp")
        tmp_l.write_text(existing + sep + block, encoding="utf-8")
        tmp_l.replace(learned_path)

        remaining = [l for l in pending if l["id"].upper() != lid]
        tmp_p = pending_path.with_suffix(".tmp")
        tmp_p.write_text(render_lessons(remaining), encoding="utf-8")
        tmp_p.replace(pending_path)
        return True, f"Đã duyệt {lid} -> {new_id} [{target['group']}] {target['title']}"


def reject_pending(lid, pending_path, lock_path):
    lid = lid.strip().upper()
    pending_path, lock_path = Path(pending_path), Path(lock_path)
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    with open(lock_path, "w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        pending = load_lessons(pending_path)
        remaining = [l for l in pending if l["id"].upper() != lid]
        if len(remaining) == len(pending):
            return False, f"Không tìm thấy bài học chờ duyệt {lid}."
        tmp_p = pending_path.with_suffix(".tmp")
        tmp_p.write_text(render_lessons(remaining), encoding="utf-8")
        tmp_p.replace(pending_path)
        return True, f"Đã bỏ qua bài học {lid}."


if __name__ == "__main__":
    demo = {"title": "Thêm nút Pause vào HUD", "files": ["scenes/hud.tscn", "scripts/hud.gd"]}
    print(task_groups(demo))
    print(build_lessons_block(demo))
    print("--- retry ---")
    print(build_lessons_block(demo, 'SCRIPT ERROR: Parse Error: Cannot infer the type of "x"'))
