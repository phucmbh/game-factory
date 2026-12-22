"""Tìm game tương tự và đọc review thật trên Google Play (CH Play) để tổng hợp điểm cải tiến."""
import re

PKG_RE = re.compile(r"(?:[?&]id=)([a-zA-Z0-9_]+(?:\.[a-zA-Z0-9_]+)+)")
RAW_PKG_RE = re.compile(r"^[a-zA-Z0-9_]+(?:\.[a-zA-Z0-9_]+){2,}$")


def _extract_app_id(query):
    q = (query or "").strip()
    m = PKG_RE.search(q)
    if m:
        return m.group(1)
    if RAW_PKG_RE.match(q):
        return q
    return None


def fetch_playstore_reviews(query, max_apps=2, reviews_per_app=25):
    """Nhận tên game, thể loại hoặc link/package CH Play -> trả về (danh sách app, chuỗi review tóm gọn)."""
    from google_play_scraper import Sort, app as gp_app, reviews as gp_reviews, search as gp_search

    app_id = _extract_app_id(query)
    targets = []
    if app_id:
        try:
            info = gp_app(app_id, lang="vi", country="vn")
            targets.append({"appId": app_id, "title": info.get("title", app_id), "score": info.get("score")})
        except Exception:
            targets.append({"appId": app_id, "title": app_id, "score": None})
    else:
        for lang, country in (("vi", "vn"), ("en", "us")):
            try:
                hits = gp_search(query, lang=lang, country=country, n_hits=max_apps + 2)
            except Exception:
                hits = []
            for h in hits or []:
                aid = h.get("appId")
                if aid and not any(t["appId"] == aid for t in targets):
                    targets.append({"appId": aid, "title": h.get("title", aid), "score": h.get("score")})
                if len(targets) >= max_apps:
                    break
            if len(targets) >= max_apps:
                break

    if not targets:
        return [], ""

    blocks = []
    for t in targets[:max_apps]:
        aid = t["appId"]
        collected = []
        # Lấy cả review góp ý/chê (1-3 sao) và review khen (4-5 sao), ưu tiên tiếng Việt rồi tiếng Anh
        for lang, country in (("vi", "vn"), ("en", "us")):
            if len(collected) >= reviews_per_app:
                break
            for score_filter in (2, 3, 1, 5):
                if len(collected) >= reviews_per_app:
                    break
                try:
                    batch, _ = gp_reviews(
                        aid,
                        lang=lang,
                        country=country,
                        sort=Sort.MOST_RELEVANT,
                        count=8,
                        filter_score_with=score_filter,
                    )
                except Exception:
                    continue
                for r in batch or []:
                    txt = " ".join(str(r.get("content") or "").split())
                    if len(txt) < 15:
                        continue
                    collected.append(f"[{r.get('score', '?')}★] {txt[:260]}")
                    if len(collected) >= reviews_per_app:
                        break
        if collected:
            rating = f" ({t['score']:.1f}★)" if isinstance(t.get("score"), (int, float)) else ""
            blocks.append(f"### {t['title']}{rating} [{aid}]\n" + "\n".join(collected))

    return targets[:max_apps], "\n\n".join(blocks)
