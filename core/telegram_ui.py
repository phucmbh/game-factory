"""Giao diện thẻ HTML, bàn phím nhanh, InlineKeyboard và điều khiển tiến trình Autopilot cho Telegram Bot."""
import html
import subprocess
import sys

from telegram import (
    ForceReply,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    ReplyKeyboardMarkup,
)

import orchestrator as o

QUICK_KB = ReplyKeyboardMarkup(
    [
        ["💡 Ý tưởng mới", "✨ Cải tiến game"],
        ["📝 Hàng đợi", "🚀 Autopilot"],
        ["🌐 Web Preview", "📋 Bảng điều khiển"],
    ],
    resize_keyboard=True,
)


def esc(s):
    return html.escape(str(s or ""))


def is_worker_busy():
    o.DATA.mkdir(parents=True, exist_ok=True)
    lock_file = str(o.DATA / "run.lock")
    return subprocess.run(["flock", "-n", lock_file, "true"], capture_output=True).returncode != 0


def autopilot_on():
    return o.AUTOPILOT_FLAG.exists()


def wake_autopilot():
    """Đảm bảo tiến trình autopilot đang chạy nếu cờ AUTOPILOT_FLAG đang bật."""
    if not autopilot_on():
        return False
    if is_worker_busy():
        return True
    o.DATA.mkdir(parents=True, exist_ok=True)
    lock_file = str(o.DATA / "run.lock")
    log_file = o.DATA / "cron.log"
    with open(log_file, "a", encoding="utf-8") as lf:
        subprocess.Popen(
            ["flock", "-n", lock_file, sys.executable, str(o.APP / "orchestrator.py"), "autopilot"],
            cwd=str(o.APP),
            stdout=lf,
            stderr=subprocess.STDOUT,
            start_new_session=True,
        )
    return True


def start_autopilot():
    o.DATA.mkdir(parents=True, exist_ok=True)
    o.AUTOPILOT_FLAG.write_text("1", encoding="utf-8")
    wake_autopilot()
    return "🚀 Đã BẬT Autopilot! Xưởng sẽ tự chạy nối tiếp toàn bộ hàng đợi và gửi ảnh + link chơi thử sau mỗi task."


def stop_autopilot():
    o.AUTOPILOT_FLAG.unlink(missing_ok=True)
    if is_worker_busy():
        return "⏸️ Đã tắt Autopilot. Xưởng sẽ dừng hẳn sau khi xong task đang chạy dở."
    return "⏸️ Đã tắt Autopilot."


def dashboard_html():
    busy = is_worker_busy()
    ap = autopilot_on()
    if ap and busy:
        state = "🟢 <b>Autopilot ĐANG CHẠY hàng đợi...</b>"
    elif ap:
        state = "🟡 <b>Autopilot ĐANG BẬT (chờ task mới)</b>"
    elif busy:
        state = "🟠 <b>Đang hoàn tất task cuối rồi dừng</b>"
    else:
        state = "⚪ <b>Autopilot đang tắt</b>"
    pending_gdd = o.get_pending_gdd()
    pending_imp = o.get_pending_improve()
    extra = ""
    if pending_gdd:
        extra += "\n📝 <i>Có 1 bản thiết kế GDD đang chờ duyệt</i>"
    if pending_imp:
        extra += "\n✨ <i>Có 1 bản đề xuất cải tiến đang chờ duyệt</i>"
    return (
        f"🏭 <b>XƯỞNG GAME TỰ ĐỘNG</b>\n"
        f"━━━━━━━━━━━━━━━\n"
        f"⚙️ {state}\n"
        f"📊 {esc(o.status())}{extra}\n\n"
        f"<i>Bấm 💡 Ý tưởng mới hoặc ✨ Cải tiến game — mọi đề xuất đều gửi về đây để bạn duyệt trước khi chạy.</i>"
    )


def main_menu_markup():
    ap_btn = (
        InlineKeyboardButton("⏸️ Tạm dừng Autopilot", callback_data="ap:stop")
        if autopilot_on()
        else InlineKeyboardButton("🚀 Bật Autopilot", callback_data="ap:start")
    )
    rows = [
        [
            InlineKeyboardButton("💡 Ý tưởng mới", callback_data="ask:idea"),
            InlineKeyboardButton("✨ Cải tiến game", callback_data="ask:improve"),
        ],
        [
            ap_btn,
            InlineKeyboardButton("📝 Hàng đợi", callback_data="act:backlog"),
        ],
        [
            InlineKeyboardButton("➕ Thêm task lẻ", callback_data="ask:addtask"),
            InlineKeyboardButton("🧪 Test & Preview", callback_data="act:test"),
            InlineKeyboardButton("🌐 Web", callback_data="act:web"),
        ],
        [
            InlineKeyboardButton("🧠 Bài học", callback_data="act:lessons"),
            InlineKeyboardButton("🔍 Lint docs", callback_data="act:lint"),
            InlineKeyboardButton("💾 Backup", callback_data="act:backup"),
        ],
        [
            InlineKeyboardButton("🔄 Sync R2", callback_data="act:syncassets"),
            InlineKeyboardButton("🔁 Sync Git", callback_data="act:syncfactory"),
            InlineKeyboardButton("📜 Xem Log", callback_data="act:log"),
        ],
    ]
    if o.get_pending_improve():
        rows.insert(0, [InlineKeyboardButton("✨ Xem đề xuất cải tiến chờ duyệt", callback_data="act:imp_view")])
    if o.get_pending_gdd():
        rows.insert(0, [InlineKeyboardButton("📄 Xem bản thiết kế GDD chờ duyệt", callback_data="act:gdd_view")])
    return InlineKeyboardMarkup(rows)


def gdd_preview_view(gdd_md, docs, tasks):
    doc_names = ", ".join(d["path"] for d in (docs or [])) or "chưa có"
    task_lines = "\n".join(f"  {i + 1}. <b>{esc(t['title'])}</b>" for i, t in enumerate(tasks))
    gdd_trim = gdd_md[:2000] + ("\n..." if len(gdd_md) > 2000 else "")
    text = (
        f"📄 <b>BẢN THIẾT KẾ GAME (GDD + DOCS)</b>\n"
        f"━━━━━━━━━━━━━━━\n"
        f"<pre>{esc(gdd_trim)}</pre>\n"
        f"📚 <b>Tài liệu phụ:</b> <code>{esc(doc_names)}</code>\n\n"
        f"🗂 <b>Lộ trình tự động ({len(tasks)} task):</b>\n{task_lines}"
    )
    kb = InlineKeyboardMarkup([
        [InlineKeyboardButton("✅ Duyệt GDD & Nạp hàng đợi", callback_data="gdd:approve")],
        [
            InlineKeyboardButton("✏️ Sửa / Bổ sung ý tưởng", callback_data="ask:idea_edit"),
            InlineKeyboardButton("❌ Hủy nháp", callback_data="gdd:discard"),
        ],
    ])
    return text[:4000], kb


def backlog_view():
    with o.backlog() as tasks:
        open_tasks = [t for t in tasks if t["status"] not in ("done", "rejected")]
    if not open_tasks:
        kb = InlineKeyboardMarkup([
            [
                InlineKeyboardButton("💡 Ý tưởng mới", callback_data="ask:idea"),
                InlineKeyboardButton("✨ Cải tiến game", callback_data="ask:improve"),
            ],
            [InlineKeyboardButton("🏠 Bảng điều khiển", callback_data="act:menu")],
        ])
        return "📭 <b>Hàng đợi đang trống.</b>\nBấm <b>💡 Ý tưởng mới</b> hoặc <b>✨ Cải tiến game</b> để bắt đầu.", kb
    badge = {"pending": "⏳", "proposed": "💡", "blocked": "⛔"}
    lines = [
        f"{badge.get(t['status'], '•')} <code>{esc(t['id'])}</code> [{esc(t['status'])}] {esc(t['title'])}"
        for t in open_tasks
    ]
    rows = []
    for t in open_tasks:
        if t["status"] in ("proposed", "blocked"):
            tid = t["id"]
            rows.append([
                InlineKeyboardButton(f"✅ Duyệt {tid}", callback_data=f"task_ok:{tid}"),
                InlineKeyboardButton(f"❌ Bỏ {tid}", callback_data=f"task_no:{tid}"),
            ])
        if len(rows) >= 8:
            break
    ap_btn = (
        InlineKeyboardButton("⏸️ Tạm dừng Autopilot", callback_data="ap:stop")
        if autopilot_on()
        else InlineKeyboardButton("🚀 Bật Autopilot", callback_data="ap:start")
    )
    rows.append([
        InlineKeyboardButton("➕ Thêm task lẻ", callback_data="ask:addtask"),
        ap_btn,
    ])
    rows.append([
        InlineKeyboardButton("🔄 Làm mới", callback_data="act:backlog"),
        InlineKeyboardButton("🏠 Menu", callback_data="act:menu"),
    ])
    header = f"📝 <b>HÀNG ĐỢI TASK ({len(open_tasks)})</b>\n━━━━━━━━━━━━━━━\n"
    return (header + "\n".join(lines))[:4000], InlineKeyboardMarkup(rows)


def lessons_view():
    items = o.list_pending(o.LESSONS_PENDING)
    if not items:
        return "🧠 <b>Không có bài học nào đang chờ duyệt.</b>", main_menu_markup()
    lines = [
        f"🔹 <code>{esc(l['id'])}</code> <b>[{esc(l['group'])}] {esc(l['title'])}</b>\n"
        f"   <i>keys: {esc(', '.join(l['keys']))}</i>\n"
        f"   {esc(' '.join(l['body']))}"
        for l in items
    ]
    rows = []
    for l in items[:8]:
        lid = l["id"]
        rows.append([
            InlineKeyboardButton(f"✅ Duyệt {lid}", callback_data=f"les_ok:{lid}"),
            InlineKeyboardButton(f"❌ Bỏ {lid}", callback_data=f"les_no:{lid}"),
        ])
    rows.append([
        InlineKeyboardButton("🔄 Làm mới", callback_data="act:lessons"),
        InlineKeyboardButton("🏠 Menu", callback_data="act:menu"),
    ])
    header = f"🧠 <b>BÀI HỌC CHỜ DUYỆT ({len(items)})</b>\n━━━━━━━━━━━━━━━\n"
    return (header + "\n\n".join(lines))[:4000], InlineKeyboardMarkup(rows)


def improve_preview_view(draft):
    apps = ", ".join(
        f"{a['title']} ({a['score']:.1f}★)" if isinstance(a.get("score"), (int, float)) else a["title"]
        for a in draft.get("apps", [])
    ) or "tự phân tích theo GDD"
    pts = "\n".join(f"  • {esc(p)}" for p in draft.get("points", []))
    tasks = draft.get("tasks") or []
    tlines = "\n".join(f"  {i + 1}. <b>{esc(t['title'])}</b>" for i, t in enumerate(tasks))
    text = (
        f"✨ <b>ĐỀ XUẤT CẢI TIẾN (CHỜ DUYỆT)</b>\n"
        f"━━━━━━━━━━━━━━━\n"
        f"🔎 <b>Đã soi trên CH Play:</b> {esc(apps)}\n"
        f"💬 {esc(draft.get('summary', ''))}\n\n"
        f"📌 <b>Điểm nên cải tiến:</b>\n{pts}\n\n"
        f"🗂 <b>Task đề xuất ({len(tasks)}):</b>\n{tlines}"
    )
    kb = InlineKeyboardMarkup([
        [InlineKeyboardButton("✅ Duyệt & Nạp vào hàng đợi", callback_data="imp:approve")],
        [
            InlineKeyboardButton("✏️ Sửa / Bổ sung", callback_data="ask:improve_edit"),
            InlineKeyboardButton("❌ Hủy nháp", callback_data="imp:discard"),
        ],
    ])
    return text[:4000], kb


def playstore_report_view(rep):
    app_names = ", ".join(
        f"{a['title']} ({a['score']:.1f}★)" if isinstance(a.get("score"), (int, float)) else a["title"]
        for a in rep.get("apps", [])
    )

    def _bullets(items):
        return "\n".join(f"  • {esc(x)}" for x in items) if items else "  • (Không có)"

    tasks = rep.get("tasks") or []
    task_lines = "\n".join(f"  {i + 1}. <b>{esc(t['title'])}</b>" for i, t in enumerate(tasks))
    text = (
        f"📱 <b>PHÂN TÍCH REVIEW CH PLAY</b>\n"
        f"━━━━━━━━━━━━━━━\n"
        f"🔎 <b>Game đã soi:</b> {esc(app_names)}\n"
        f"💬 {esc(rep.get('summary', ''))}\n\n"
        f"🎮 <b>Gameplay cần cải tiến:</b>\n{_bullets(rep.get('gameplay', []))}\n\n"
        f"🎨 <b>Đồ họa cần cải tiến:</b>\n{_bullets(rep.get('graphics', []))}\n\n"
        f"🖥️ <b>Giao diện (UI) cần cải tiến:</b>\n{_bullets(rep.get('ui', []))}\n\n"
        f"🛠️ <b>Đề xuất task ({len(tasks)}):</b>\n{task_lines}"
    )
    kb = InlineKeyboardMarkup([
        [InlineKeyboardButton("➕ Nạp task cải tiến vào hàng đợi", callback_data="ps:queue")],
        [
            InlineKeyboardButton("💡 Tạo GDD mới từ báo cáo này", callback_data="ps:togdd"),
            InlineKeyboardButton("🏠 Menu", callback_data="act:menu"),
        ],
    ])
    return text[:4000], kb


def force_reply(placeholder):
    return ForceReply(selective=True, input_field_placeholder=placeholder[:64])
