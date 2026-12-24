"""Game Director: phân tích game tham khảo + review CH Play, soạn GDD/docs/lộ trình và cải tiến game."""
import json
from pathlib import Path

from core.config import BRANCH, DATA, GDD_PENDING, IMPROVE_PENDING, PLAYSTORE_REPORT, REPO
from core.infra import ask, git, parse_json, read, reset_repo
from core.playstore_research import fetch_playstore_reviews
from core.state import add_task


def get_pending_gdd():
    if not GDD_PENDING.exists():
        return None
    try:
        return json.loads(GDD_PENDING.read_text(encoding="utf-8"))
    except Exception:
        return None


def draft_gdd(idea_text="", feedback=""):
    """Game Director (group/game-lead): phân tích game tham khảo + review CH Play, viết GDD.md + docs/*.md + lộ trình 10-14 task."""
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


def discard_gdd():
    if GDD_PENDING.exists():
        GDD_PENDING.unlink(missing_ok=True)
        return True
    return False


def get_pending_improve():
    if not IMPROVE_PENDING.exists():
        return None
    try:
        return json.loads(IMPROVE_PENDING.read_text(encoding="utf-8"))
    except Exception:
        return None


def improve_from_playstore(focus_area="", feedback=""):
    """Tự đọc GDD + cào review CH Play, soạn bản nháp cải tiến gửi Telegram duyệt (chưa nạp hàng đợi)."""
    existing = get_pending_improve() if feedback else None
    gdd = read("GDD.md", 3000)
    if existing and feedback:
        query = existing.get("query", "")
        apps = existing.get("apps", [])
        user = (
            f"# GDD game hiện tại\n{gdd}\n\n"
            f"# Bản nháp cải tiến hiện tại\n{json.dumps(existing, ensure_ascii=False)[:5000]}\n\n"
            f"# Yêu cầu chỉnh sửa / bổ sung của người dùng\n{feedback}"
        )
    else:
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
        apps = [{"title": a["title"], "score": a.get("score")} for a in apps]
        user = (
            f"# GDD game hiện tại\n{gdd}\n\n"
            f"# Người dùng muốn cải tiến ở đâu\n{focus_area}\n\n"
            + (f"# Review thật trên CH Play (từ khóa: {query})\n{raw_reviews[:9000]}" if raw_reviews else "# (Không lấy được review CH Play, hãy phân tích dựa trên GDD và kinh nghiệm thể loại)")
        )

    system = (
        "Bạn là Game Product Director cho Godot 4.8.\n"
        "Người dùng muốn cải tiến một mảng cụ thể của game hiện tại. Dựa vào GDD hiện tại, yêu cầu của người dùng "
        "và review thực tế từ người chơi trên CH Play của các game cùng thể loại (nếu có), hãy:\n"
        "1. Tổng hợp ngắn gọn 3-5 điểm cải tiến quan trọng nhất tập trung đúng vào chỗ người dùng yêu cầu.\n"
        "2. Đề xuất 2-4 task code/scene cụ thể, nhỏ gọn (chỉ trong scripts/, scenes/, assets/, tests/) để người dùng duyệt trước khi chạy.\n"
        'Chỉ trả về JSON: {"summary": "tóm tắt 1-2 câu", "points": ["..."], "tasks": [{"title": "...", "description": "..."}]}.'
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
    draft = {
        "focus": focus_area or (existing.get("focus", "") if existing else ""),
        "query": query,
        "apps": apps,
        "summary": str(data.get("summary") or "").strip(),
        "points": points,
        "tasks": raw_tasks,
    }
    DATA.mkdir(parents=True, exist_ok=True)
    tmp = IMPROVE_PENDING.with_suffix(".tmp")
    tmp.write_text(json.dumps(draft, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(IMPROVE_PENDING)
    return draft


def approve_improve():
    """Chỉ nạp các task cải tiến đã duyệt vào hàng đợi (không tự bật chạy)."""
    draft = get_pending_improve()
    if not draft or not draft.get("tasks"):
        return False, "Không có bản nháp cải tiến nào đang chờ duyệt.", []
    ids = [add_task(t["title"], [], "pending", t.get("description", "")) for t in draft["tasks"]]
    IMPROVE_PENDING.unlink(missing_ok=True)
    return True, f"Đã duyệt & nạp {len(ids)} task cải tiến vào hàng đợi: {', '.join(ids)}", ids


def discard_improve():
    if IMPROVE_PENDING.exists():
        IMPROVE_PENDING.unlink(missing_ok=True)
        return True
    return False


def analyze_playstore(query):
    """Phân tích trực tiếp review CH Play theo từ khóa/link (dùng khi gọi lệnh /chplay)."""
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
    data = parse_json(ask("game-lead", system, f"# Từ khóa / Game: {query}\n\n# Review thật từ CH Play\n{raw_reviews[:10000]}"))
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


def queue_playstore_tasks():
    rep = get_playstore_report()
    if not rep or not rep.get("tasks"):
        return False, "Chưa có báo cáo CH Play hoặc không có task cải tiến nào.", []
    ids = [add_task(t["title"], [], "pending", t.get("description", "")) for t in rep["tasks"]]
    return True, f"Đã nạp {len(ids)} task cải tiến từ review CH Play vào hàng đợi: {', '.join(ids)}", ids
