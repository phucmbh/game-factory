"""Hệ thống LLM Wiki tối giản: chọn tài liệu docs/*.md theo task và đối chiếu lệch tài liệu."""
import re

import requests

from core.config import DOC_INDEX_LINE, REPO
from core.infra import ask, git, read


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
