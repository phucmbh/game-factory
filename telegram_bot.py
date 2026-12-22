"""Bot điều khiển có giao diện thẻ HTML + Hàng đợi Autopilot + ForceReply: chỉ trả lời đúng TELEGRAM_CHAT_ID."""
import asyncio
import html
import os
import subprocess
import sys

from telegram import (
    BotCommand,
    ForceReply,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    ReplyKeyboardMarkup,
    Update,
)
from telegram.ext import (
    Application,
    CallbackQueryHandler,
    CommandHandler,
    ContextTypes,
    MessageHandler,
    filters,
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


def _esc(s):
    return html.escape(str(s or ""))


def _is_worker_busy():
    o.DATA.mkdir(parents=True, exist_ok=True)
    lock_file = str(o.DATA / "run.lock")
    return subprocess.run(["flock", "-n", lock_file, "true"], capture_output=True).returncode != 0


def _autopilot_on():
    return o.AUTOPILOT_FLAG.exists()


def _wake_autopilot():
    """Đảm bảo tiến trình autopilot đang chạy nếu cờ AUTOPILOT_FLAG đang bật."""
    if not _autopilot_on():
        return False
    if _is_worker_busy():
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


def _start_autopilot():
    o.DATA.mkdir(parents=True, exist_ok=True)
    o.AUTOPILOT_FLAG.write_text("1", encoding="utf-8")
    _wake_autopilot()
    return "🚀 Đã BẬT Autopilot! Xưởng sẽ tự chạy nối tiếp toàn bộ hàng đợi và gửi ảnh + link chơi thử sau mỗi task."


def _stop_autopilot():
    o.AUTOPILOT_FLAG.unlink(missing_ok=True)
    if _is_worker_busy():
        return "⏸️ Đã tắt Autopilot. Xưởng sẽ dừng hẳn sau khi xong task đang chạy dở."
    return "⏸️ Đã tắt Autopilot."


def _dashboard_html():
    busy = _is_worker_busy()
    ap = _autopilot_on()
    if ap and busy:
        state = "🟢 <b>Autopilot ĐANG CHẠY hàng đợi...</b>"
    elif ap:
        state = "🟡 <b>Autopilot ĐANG BẬT (chờ task mới)</b>"
    elif busy:
        state = "🟠 <b>Đang hoàn tất task cuối rồi dừng</b>"
    else:
        state = "⚪ <b>Autopilot đang tắt</b>"
    pending_gdd = o.get_pending_gdd()
    gdd_line = "\n📝 <i>Có 1 bản thiết kế GDD đang chờ duyệt</i>" if pending_gdd else ""
    return (
        f"🏭 <b>XƯỞNG GAME TỰ ĐỘNG</b>\n"
        f"━━━━━━━━━━━━━━━\n"
        f"⚙️ {state}\n"
        f"📊 {_esc(o.status())}{gdd_line}\n\n"
        f"<i>Bấm 💡 Ý tưởng mới để AI tự phân tích game &amp; lập lộ trình từ A→Z, hoặc ➕ Thêm vào hàng đợi để bổ sung yêu cầu.</i>"
    )


def main_menu_markup():
    ap_btn = (
        InlineKeyboardButton("⏸️ Tạm dừng Autopilot", callback_data="ap:stop")
        if _autopilot_on()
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
            InlineKeyboardButton("🧠 Bài học", callback_data="act:lessons"),
            InlineKeyboardButton("🌐 Web", callback_data="act:web"),
        ],
        [
            InlineKeyboardButton("🔍 Lint docs", callback_data="act:lint"),
            InlineKeyboardButton("💾 Backup", callback_data="act:backup"),
            InlineKeyboardButton("🔄 Sync R2", callback_data="act:syncassets"),
        ],
        [
            InlineKeyboardButton("🔁 Sync Git", callback_data="act:syncfactory"),
            InlineKeyboardButton("📊 Làm mới", callback_data="act:status"),
            InlineKeyboardButton("📜 Xem Log", callback_data="act:log"),
        ],
    ]
    if o.get_pending_gdd():
        rows.insert(0, [InlineKeyboardButton("📄 Xem bản thiết kế GDD chờ duyệt", callback_data="act:gdd_view")])
    return InlineKeyboardMarkup(rows)


def _gdd_preview_view(gdd_md, docs, tasks):
    doc_names = ", ".join(d["path"] for d in (docs or [])) or "chưa có"
    task_lines = "\n".join(f"  {i + 1}. <b>{_esc(t['title'])}</b>" for i, t in enumerate(tasks))
    gdd_trim = gdd_md[:2000] + ("\n..." if len(gdd_md) > 2000 else "")
    text = (
        f"📄 <b>BẢN THIẾT KẾ GAME (GDD + DOCS)</b>\n"
        f"━━━━━━━━━━━━━━━\n"
        f"<pre>{_esc(gdd_trim)}</pre>\n"
        f"📚 <b>Tài liệu phụ:</b> <code>{_esc(doc_names)}</code>\n\n"
        f"🗂 <b>Lộ trình tự động ({len(tasks)} task):</b>\n{task_lines}"
    )
    kb = InlineKeyboardMarkup([
        [InlineKeyboardButton("✅ Duyệt & Tự chạy toàn bộ hàng đợi", callback_data="gdd:approve")],
        [
            InlineKeyboardButton("✏️ Sửa / Bổ sung ý tưởng", callback_data="ask:idea_edit"),
            InlineKeyboardButton("❌ Hủy nháp", callback_data="gdd:discard"),
        ],
    ])
    return text[:4000], kb


def _backlog_view():
    with o.backlog() as tasks:
        open_tasks = [t for t in tasks if t["status"] not in ("done", "rejected")]
    if not open_tasks:
        kb = InlineKeyboardMarkup([
            [
                InlineKeyboardButton("💡 Ý tưởng mới", callback_data="ask:idea"),
                InlineKeyboardButton("➕ Thêm vào hàng đợi", callback_data="ask:addtask"),
            ],
            [InlineKeyboardButton("🏠 Bảng điều khiển", callback_data="act:menu")],
        ])
        return "📭 <b>Hàng đợi đang trống.</b>\nBấm <b>💡 Ý tưởng mới</b> hoặc <b>➕ Thêm vào hàng đợi</b> để bắt đầu.", kb
    badge = {"pending": "⏳", "proposed": "💡", "blocked": "⛔"}
    lines = [
        f"{badge.get(t['status'], '•')} <code>{_esc(t['id'])}</code> [{_esc(t['status'])}] {_esc(t['title'])}"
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
        if _autopilot_on()
        else InlineKeyboardButton("🚀 Bật Autopilot", callback_data="ap:start")
    )
    rows.append([
        InlineKeyboardButton("➕ Thêm vào hàng đợi", callback_data="ask:addtask"),
        ap_btn,
    ])
    rows.append([
        InlineKeyboardButton("🔄 Làm mới", callback_data="act:backlog"),
        InlineKeyboardButton("🏠 Menu", callback_data="act:menu"),
    ])
    header = f"📝 <b>HÀNG ĐỢI TASK ({len(open_tasks)})</b>\n━━━━━━━━━━━━━━━\n"
    return (header + "\n".join(lines))[:4000], InlineKeyboardMarkup(rows)


def _lessons_view():
    items = o.list_pending(o.LESSONS_PENDING)
    if not items:
        return "🧠 <b>Không có bài học nào đang chờ duyệt.</b>", main_menu_markup()
    lines = [
        f"🔹 <code>{_esc(l['id'])}</code> <b>[{_esc(l['group'])}] {_esc(l['title'])}</b>\n"
        f"   <i>keys: {_esc(', '.join(l['keys']))}</i>\n"
        f"   {_esc(' '.join(l['body']))}"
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


async def _prompt_input(msg, c, mode, prompt_html, placeholder):
    c.user_data["awaiting"] = mode
    await msg.reply_text(
        prompt_html,
        parse_mode="HTML",
        reply_markup=ForceReply(selective=True, input_field_placeholder=placeholder[:64]),
    )


async def _do_draft_gdd(msg, idea_text="", feedback=""):
    status_msg = await msg.reply_text("🧠 Game Director đang cào review CH Play, phân tích game tham khảo, viết GDD + docs/ và lập lộ trình 10–14 task...")
    try:
        gdd_md, docs, tasks = await asyncio.to_thread(o.draft_gdd, idea_text, feedback)
        text, kb = _gdd_preview_view(gdd_md, docs, tasks)
        await status_msg.delete()
        await msg.reply_text(text, parse_mode="HTML", reply_markup=kb)
    except Exception as e:
        await status_msg.edit_text(f"❌ Soạn GDD lỗi: {type(e).__name__}: {str(e)[:400]}")


def _playstore_report_view(rep):
    app_names = ", ".join(
        f"{a['title']} ({a['score']:.1f}★)" if isinstance(a.get("score"), (int, float)) else a["title"]
        for a in rep.get("apps", [])
    )
    def _bullets(items):
        return "\n".join(f"  • {_esc(x)}" for x in items) if items else "  • (Không có)"
    tasks = rep.get("tasks") or []
    task_lines = "\n".join(f"  {i + 1}. <b>{_esc(t['title'])}</b>" for i, t in enumerate(tasks))
    text = (
        f"📱 <b>PHÂN TÍCH REVIEW CH PLAY</b>\n"
        f"━━━━━━━━━━━━━━━\n"
        f"🔎 <b>Game đã soi:</b> {_esc(app_names)}\n"
        f"💬 {_esc(rep.get('summary', ''))}\n\n"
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


async def _do_improve(msg, focus_area):
    status_msg = await msg.reply_text("✨ Đang tự đọc GDD, lên CH Play tổng hợp review game cùng thể loại và tự tạo task cải tiến vào hàng đợi...")
    try:
        res = await asyncio.to_thread(o.improve_from_playstore, focus_area)
        if _autopilot_on():
            await asyncio.to_thread(_wake_autopilot)
            ap_note = "\n🚀 <i>Autopilot đang bật — các task cải tiến sẽ tự động chạy ngay!</i>"
        else:
            ap_note = "\n⚪ <i>Bấm 🚀 Bật Autopilot để xưởng tự chạy các task cải tiến này.</i>"
        apps = ", ".join(
            f"{a['title']} ({a['score']:.1f}★)" if isinstance(a.get("score"), (int, float)) else a["title"]
            for a in res.get("apps", [])
        ) or "tự phân tích theo GDD"
        pts = "\n".join(f"  • {_esc(p)}" for p in res.get("points", []))
        tlines = "\n".join(
            f"  • <code>{_esc(tid)}</code> <b>{_esc(t['title'])}</b>"
            for tid, t in zip(res["ids"], res["tasks"])
        )
        text = (
            f"✨ <b>ĐÃ TỔNG HỢP REVIEW CH PLAY &amp; NẠP HÀNG ĐỢI</b>\n"
            f"━━━━━━━━━━━━━━━\n"
            f"🔎 <b>Đã soi trên CH Play:</b> {_esc(apps)}\n"
            f"💬 {_esc(res.get('summary', ''))}\n\n"
            f"📌 <b>Điểm cần cải tiến:</b>\n{pts}\n\n"
            f"🗂 <b>Đã tự nạp {len(res['ids'])} task vào hàng đợi:</b>\n{tlines}{ap_note}"
        )
        await status_msg.delete()
        await msg.reply_text(text[:4000], parse_mode="HTML", reply_markup=main_menu_markup())
    except Exception as e:
        await status_msg.edit_text(f"❌ Cải tiến game lỗi: {type(e).__name__}: {str(e)[:400]}")


async def _do_playstore(msg, query):
    status_msg = await msg.reply_text("📱 Đang tìm game trên CH Play, đọc review người chơi và tổng hợp điểm cải tiến...")
    try:
        rep = await asyncio.to_thread(o.analyze_playstore, query)
        text, kb = _playstore_report_view(rep)
        await status_msg.delete()
        await msg.reply_text(text, parse_mode="HTML", reply_markup=kb)
    except Exception as e:
        await status_msg.edit_text(f"❌ Phân tích CH Play lỗi: {type(e).__name__}: {str(e)[:400]}")


async def _do_add_task(msg, raw_text):
    title, _, files = raw_text.partition("|")
    if not title.strip():
        return await msg.reply_text("Vui lòng nhập mô tả việc cần làm.")
    tid = o.add_task(title.strip(), [f.strip() for f in files.split(",") if f.strip()])
    if _autopilot_on():
        await asyncio.to_thread(_wake_autopilot)
        note = "\n🚀 <i>Autopilot đang bật — task sẽ tự động chạy theo hàng đợi.</i>"
        kb = InlineKeyboardMarkup([[
            InlineKeyboardButton("➕ Thêm task nữa", callback_data="ask:addtask"),
            InlineKeyboardButton("📝 Xem hàng đợi", callback_data="act:backlog"),
        ]])
    else:
        note = "\n⚪ <i>Autopilot đang tắt — bấm 🚀 Bật Autopilot để xưởng tự chạy hàng đợi.</i>"
        kb = InlineKeyboardMarkup([[
            InlineKeyboardButton("🚀 Bật Autopilot ngay", callback_data="ap:start"),
            InlineKeyboardButton("➕ Thêm task nữa", callback_data="ask:addtask"),
        ]])
    await msg.reply_text(
        f"✅ Đã đưa vào hàng đợi <code>{_esc(tid)}</code>: <b>{_esc(title.strip())}</b>{note}",
        parse_mode="HTML",
        reply_markup=kb,
    )


async def menu(u: Update, c: ContextTypes.DEFAULT_TYPE):
    c.user_data.pop("awaiting", None)
    await u.message.reply_text(_dashboard_html(), parse_mode="HTML", reply_markup=main_menu_markup())


async def start(u: Update, c: ContextTypes.DEFAULT_TYPE):
    c.user_data.pop("awaiting", None)
    await u.message.reply_text("✨ Đã bật thanh phím nhanh ở dưới.", reply_markup=QUICK_KB)
    await menu(u, c)


async def status(u: Update, c: ContextTypes.DEFAULT_TYPE):
    await u.message.reply_text(_dashboard_html(), parse_mode="HTML", reply_markup=main_menu_markup())


async def show(u: Update, c: ContextTypes.DEFAULT_TYPE):
    text, kb = _backlog_view()
    await u.message.reply_text(text, parse_mode="HTML", reply_markup=kb)


async def idea_cmd(u: Update, c: ContextTypes.DEFAULT_TYPE):
    raw = " ".join(c.args).strip()
    if not raw:
        return await _prompt_input(
            u.message, c, "idea",
            "💡 <b>Nhập ý tưởng game của bạn</b> (chỉ cần 1–2 câu, AI sẽ tự tham khảo game cùng thể loại và lên lộ trình trọn bộ):",
            "VD: Game 2D thời xưa solo đánh quái thăng cấp qua màn",
        )
    await _do_draft_gdd(u.message, idea_text=raw)


async def improve_cmd(u: Update, c: ContextTypes.DEFAULT_TYPE):
    raw = " ".join(c.args).strip()
    if not raw:
        return await _prompt_input(
            u.message, c, "improve",
            "✨ <b>Bạn muốn cải tiến ở đâu?</b> (Xưởng sẽ tự lên CH Play đọc review game cùng thể loại, tổng hợp và tự đẩy task vào hàng đợi):",
            "VD: Cải tiến gameplay đánh boss và giao diện HUD cho gọn",
        )
    await _do_improve(u.message, raw)


async def chplay_cmd(u: Update, c: ContextTypes.DEFAULT_TYPE):
    raw = " ".join(c.args).strip()
    if not raw:
        return await _prompt_input(
            u.message, c, "chplay",
            "📱 <b>Nhập tên game, thể loại hoặc dán link CH Play</b> để đọc review &amp; tổng hợp điểm cải tiến:",
            "VD: Survivor.io hoặc game 2d kiếm hiệp đánh quái",
        )
    await _do_playstore(u.message, raw)


async def addtask(u: Update, c: ContextTypes.DEFAULT_TYPE):
    raw = " ".join(c.args).strip()
    if not raw:
        return await _prompt_input(
            u.message, c, "addtask",
            "➕ <b>Nhập việc cần thêm vào hàng đợi</b> (không cần ghi tên file):",
            "VD: Giảm tốc độ đạn của boss đi 30% và thêm âm thanh",
        )
    await _do_add_task(u.message, raw)


async def autopilot_toggle_cmd(u: Update, c: ContextTypes.DEFAULT_TYPE):
    msg = await asyncio.to_thread(_stop_autopilot if _autopilot_on() else _start_autopilot)
    await u.message.reply_text(msg, reply_markup=main_menu_markup())


async def approve(u: Update, c: ContextTypes.DEFAULT_TYPE):
    ok = bool(c.args) and o.set_status(c.args[0].upper(), "pending")
    if ok and _autopilot_on():
        await asyncio.to_thread(_wake_autopilot)
    await u.message.reply_text("✅ Đã đưa vào hàng đợi." if ok else "Cú pháp: /approve T001")


async def reject(u: Update, c: ContextTypes.DEFAULT_TYPE):
    ok = bool(c.args) and o.set_status(c.args[0].upper(), "rejected")
    await u.message.reply_text("🗑️ Đã bỏ qua task." if ok else "Cú pháp: /reject T001")


async def pendinglessons(u: Update, c: ContextTypes.DEFAULT_TYPE):
    text, kb = _lessons_view()
    await u.message.reply_text(text, parse_mode="HTML", reply_markup=kb)


async def approvelesson(u: Update, c: ContextTypes.DEFAULT_TYPE):
    if not c.args:
        return await u.message.reply_text("Cú pháp: /approvelesson P1A2B3")
    ok, msg = o.approve_pending(c.args[0], o.LESSONS_PENDING, o.LESSONS_LEARNED, o.LESSONS_LOCK)
    if ok:
        _, sync_msg = await asyncio.to_thread(o.sync_factory_repo, f"lesson: {msg}")
        msg = f"{msg}\n{sync_msg}"
    await u.message.reply_text(msg)


async def rejectlesson(u: Update, c: ContextTypes.DEFAULT_TYPE):
    if not c.args:
        return await u.message.reply_text("Cú pháp: /rejectlesson P1A2B3")
    _, msg = o.reject_pending(c.args[0], o.LESSONS_PENDING, o.LESSONS_LOCK)
    await u.message.reply_text(msg)


async def log(u: Update, c: ContextTypes.DEFAULT_TYPE):
    p = o.DATA / "cron.log"
    text = p.read_text(encoding="utf-8", errors="replace")[-3500:] if p.exists() else ""
    await u.message.reply_text(text or "Chưa có log.")


async def lint(u: Update, c: ContextTypes.DEFAULT_TYPE):
    await u.message.reply_text("🔍 Đang kiểm tra tài liệu...")
    report = await asyncio.to_thread(o.lint_docs)
    await u.message.reply_text(report[-4000:])


async def web(u: Update, c: ContextTypes.DEFAULT_TYPE):
    await u.message.reply_text("🌐 Đang export bản Web (HTML5)...")
    tag = ""
    try:
        tag = await asyncio.to_thread(o.git, "rev-parse", "--short", "HEAD")
    except Exception:
        pass
    ok, info = await asyncio.to_thread(o.export_web, tag)
    await u.message.reply_text(f"🎮 Chơi thử Web: {info}" if ok else info[-3500:])


async def backup(u: Update, c: ContextTypes.DEFAULT_TYPE):
    zip_path, count, r2_key = await asyncio.to_thread(o.backup_now)
    try:
        caption = f"💾 Backup {count} file trạng thái/bài học." + (f"\nR2: {r2_key}" if r2_key else "")
        with open(zip_path, "rb") as f:
            await u.message.reply_document(document=f, filename=zip_path.name, caption=caption)
    finally:
        zip_path.unlink(missing_ok=True)


async def syncassets(u: Update, c: ContextTypes.DEFAULT_TYPE):
    await u.message.reply_text("🔄 Đang đồng bộ kho asset với Cloudflare R2...")
    _, _, msg = await asyncio.to_thread(o.sync_assets_now)
    await u.message.reply_text(msg)


async def syncfactory(u: Update, c: ContextTypes.DEFAULT_TYPE):
    await u.message.reply_text("🔁 Đang đồng bộ mã nguồn xưởng & LESSONS_LEARNED.md với GitHub...")
    _, msg = await asyncio.to_thread(o.sync_factory_repo)
    await u.message.reply_text(msg)


async def handle_text(u: Update, c: ContextTypes.DEFAULT_TYPE):
    text = (u.message.text or "").strip()
    if text == "💡 Ý tưởng mới":
        return await _prompt_input(
            u.message, c, "idea",
            "💡 <b>Nhập ý tưởng game của bạn</b> (chỉ cần 1–2 câu, AI sẽ tự tham khảo game cùng thể loại và lên lộ trình trọn bộ):",
            "VD: Game 2D thời xưa solo đánh quái thăng cấp qua màn",
        )
    if text == "✨ Cải tiến game":
        return await _prompt_input(
            u.message, c, "improve",
            "✨ <b>Bạn muốn cải tiến ở đâu?</b> (Xưởng sẽ tự lên CH Play đọc review game cùng thể loại, tổng hợp và tự đẩy task vào hàng đợi):",
            "VD: Cải tiến gameplay đánh boss và giao diện HUD cho gọn",
        )
    if text == "➕ Thêm vào hàng đợi":
        return await _prompt_input(
            u.message, c, "addtask",
            "➕ <b>Nhập việc cần thêm vào hàng đợi</b> (không cần ghi tên file):",
            "VD: Giảm tốc độ đạn của boss đi 30% và thêm âm thanh",
        )
    if text == "📱 Review CH Play":
        return await _prompt_input(
            u.message, c, "chplay",
            "📱 <b>Nhập tên game, thể loại hoặc dán link CH Play</b> để đọc review &amp; tổng hợp điểm cải tiến:",
            "VD: Survivor.io hoặc game 2d kiếm hiệp đánh quái",
        )
    quick = {
        "📋 Bảng điều khiển": menu,
        "📝 Hàng đợi": show,
        "🚀 Autopilot": autopilot_toggle_cmd,
        "🌐 Web Preview": web,
    }
    if text in quick:
        c.user_data.pop("awaiting", None)
        return await quick[text](u, c)

    mode = c.user_data.pop("awaiting", None)
    if mode == "idea":
        return await _do_draft_gdd(u.message, idea_text=text)
    if mode == "idea_edit":
        return await _do_draft_gdd(u.message, feedback=text)
    if mode == "addtask":
        return await _do_add_task(u.message, text)
    if mode == "chplay":
        return await _do_playstore(u.message, text)
    if mode == "improve":
        return await _do_improve(u.message, text)

    await u.message.reply_text(
        "Bấm <b>💡 Ý tưởng mới</b> (lên game từ đầu đến cuối) hoặc <b>➕ Thêm vào hàng đợi</b> ở bên dưới nhé!",
        parse_mode="HTML",
        reply_markup=main_menu_markup(),
    )


async def on_callback(u: Update, c: ContextTypes.DEFAULT_TYPE):
    q = u.callback_query
    allowed_id = int(os.environ["TELEGRAM_CHAT_ID"].strip())
    if not q or not u.effective_chat or u.effective_chat.id != allowed_id:
        return
    await q.answer()
    data = q.data or ""
    msg = q.message

    if data == "ask:idea":
        await _prompt_input(
            msg, c, "idea",
            "💡 <b>Nhập ý tưởng game của bạn</b> (chỉ cần 1–2 câu, AI sẽ tự tham khảo game cùng thể loại và lên lộ trình trọn bộ):",
            "VD: Game 2D thời xưa solo đánh quái thăng cấp qua màn",
        )
    elif data == "ask:idea_edit":
        await _prompt_input(
            msg, c, "idea_edit",
            "✏️ <b>Nhập nội dung muốn sửa / bổ sung vào bản thiết kế:</b>",
            "VD: Thêm vũ khí cung tên và boss rồng ở màn 3...",
        )
    elif data == "ask:addtask":
        await _prompt_input(
            msg, c, "addtask",
            "➕ <b>Nhập việc cần thêm vào hàng đợi</b> (không cần ghi tên file):",
            "VD: Giảm tốc độ đạn của boss đi 30% và thêm âm thanh",
        )
    elif data == "ask:improve":
        await _prompt_input(
            msg, c, "improve",
            "✨ <b>Bạn muốn cải tiến ở đâu?</b> (Xưởng sẽ tự lên CH Play đọc review game cùng thể loại, tổng hợp và tự đẩy task vào hàng đợi):",
            "VD: Cải tiến gameplay đánh boss và giao diện HUD cho gọn",
        )
    elif data == "ask:chplay":
        await _prompt_input(
            msg, c, "chplay",
            "📱 <b>Nhập tên game, thể loại hoặc dán link CH Play</b> để đọc review &amp; tổng hợp điểm cải tiến:",
            "VD: Survivor.io hoặc game 2d kiếm hiệp đánh quái",
        )
    elif data == "ps:queue":
        ok, res, _ = await asyncio.to_thread(o.queue_playstore_tasks)
        if ok and _autopilot_on():
            await asyncio.to_thread(_wake_autopilot)
        await msg.reply_text(f"✅ {res}" if ok else res, reply_markup=main_menu_markup())
    elif data == "ps:togdd":
        rep = o.get_playstore_report()
        if not rep:
            await msg.reply_text("Chưa có báo cáo CH Play nào.", reply_markup=main_menu_markup())
        else:
            brief = (
                f"Làm game lấy cảm hứng từ '{rep['query']}', khắc phục triệt để các điểm người chơi CH Play chê:\n"
                f"- Gameplay: {'; '.join(rep.get('gameplay', []))}\n"
                f"- Đồ họa: {'; '.join(rep.get('graphics', []))}\n"
                f"- UI: {'; '.join(rep.get('ui', []))}"
            )
            await _do_draft_gdd(msg, idea_text=brief)
    elif data == "act:gdd_view":
        draft = o.get_pending_gdd()
        if not draft:
            await msg.reply_text("Không có bản thiết kế GDD nào đang chờ duyệt.", reply_markup=main_menu_markup())
        else:
            text, kb = _gdd_preview_view(draft["gdd"], draft.get("docs", []), draft["tasks"])
            await msg.reply_text(text, parse_mode="HTML", reply_markup=kb)
    elif data == "gdd:approve":
        ok, res, _ = await asyncio.to_thread(o.approve_gdd)
        if ok:
            ap_msg = await asyncio.to_thread(_start_autopilot)
            await msg.reply_text(f"✅ {res}\n\n{ap_msg}", reply_markup=main_menu_markup())
        else:
            await msg.reply_text(res, reply_markup=main_menu_markup())
    elif data == "gdd:discard":
        o.discard_gdd()
        await msg.reply_text("🗑️ Đã hủy bản nháp GDD.", reply_markup=main_menu_markup())
    elif data == "ap:start":
        res = await asyncio.to_thread(_start_autopilot)
        await msg.reply_text(res, reply_markup=main_menu_markup())
    elif data == "ap:stop":
        res = await asyncio.to_thread(_stop_autopilot)
        await msg.reply_text(res, reply_markup=main_menu_markup())
    elif data in ("act:menu", "act:status"):
        await msg.reply_text(_dashboard_html(), parse_mode="HTML", reply_markup=main_menu_markup())
    elif data == "act:backlog":
        text, kb = _backlog_view()
        await msg.reply_text(text, parse_mode="HTML", reply_markup=kb)
    elif data == "act:lessons":
        text, kb = _lessons_view()
        await msg.reply_text(text, parse_mode="HTML", reply_markup=kb)
    elif data == "act:log":
        p = o.DATA / "cron.log"
        text = p.read_text(encoding="utf-8", errors="replace")[-3500:] if p.exists() else ""
        await msg.reply_text(text or "Chưa có log.")
    elif data == "act:lint":
        await msg.reply_text("🔍 Đang kiểm tra tài liệu...")
        report = await asyncio.to_thread(o.lint_docs)
        await msg.reply_text(report[-4000:])
    elif data == "act:web":
        await msg.reply_text("🌐 Đang export bản Web (HTML5)...")
        tag = ""
        try:
            tag = await asyncio.to_thread(o.git, "rev-parse", "--short", "HEAD")
        except Exception:
            pass
        ok, info = await asyncio.to_thread(o.export_web, tag)
        await msg.reply_text(f"🎮 Chơi thử Web: {info}" if ok else info[-3500:])
    elif data == "act:backup":
        zip_path, count, r2_key = await asyncio.to_thread(o.backup_now)
        try:
            caption = f"💾 Backup {count} file trạng thái/bài học." + (f"\nR2: {r2_key}" if r2_key else "")
            with open(zip_path, "rb") as f:
                await msg.reply_document(document=f, filename=zip_path.name, caption=caption)
        finally:
            zip_path.unlink(missing_ok=True)
    elif data == "act:syncassets":
        await msg.reply_text("🔄 Đang đồng bộ kho asset với Cloudflare R2...")
        _, _, res = await asyncio.to_thread(o.sync_assets_now)
        await msg.reply_text(res)
    elif data == "act:syncfactory":
        await msg.reply_text("🔁 Đang đồng bộ mã nguồn xưởng & LESSONS_LEARNED.md với GitHub...")
        _, res = await asyncio.to_thread(o.sync_factory_repo)
        await msg.reply_text(res)
    elif data.startswith("task_ok:"):
        tid = data.split(":", 1)[1]
        ok = o.set_status(tid, "pending")
        if ok and _autopilot_on():
            await asyncio.to_thread(_wake_autopilot)
        await msg.reply_text(f"✅ Đã đưa {tid} vào hàng đợi." if ok else f"Không tìm thấy {tid}.")
        text, kb = _backlog_view()
        await msg.reply_text(text, parse_mode="HTML", reply_markup=kb)
    elif data.startswith("task_no:"):
        tid = data.split(":", 1)[1]
        ok = o.set_status(tid, "rejected")
        await msg.reply_text(f"🗑️ Đã bỏ qua {tid}." if ok else f"Không tìm thấy {tid}.")
        text, kb = _backlog_view()
        await msg.reply_text(text, parse_mode="HTML", reply_markup=kb)
    elif data.startswith("les_ok:"):
        lid = data.split(":", 1)[1]
        ok, res = o.approve_pending(lid, o.LESSONS_PENDING, o.LESSONS_LEARNED, o.LESSONS_LOCK)
        if ok:
            _, sync_msg = await asyncio.to_thread(o.sync_factory_repo, f"lesson: {res}")
            res = f"{res}\n{sync_msg}"
        await msg.reply_text(res)
        text, kb = _lessons_view()
        await msg.reply_text(text, parse_mode="HTML", reply_markup=kb)
    elif data.startswith("les_no:"):
        lid = data.split(":", 1)[1]
        _, res = o.reject_pending(lid, o.LESSONS_PENDING, o.LESSONS_LOCK)
        await msg.reply_text(res)
        text, kb = _lessons_view()
        await msg.reply_text(text, parse_mode="HTML", reply_markup=kb)


async def post_init(app: Application):
    await app.bot.set_my_commands([
        BotCommand("start", "Mở bảng điều khiển & phím nhanh"),
        BotCommand("menu", "Hiện bảng điều khiển"),
        BotCommand("idea", "Nhập ý tưởng để Game Director lên lộ trình trọn bộ"),
        BotCommand("improve", "Nói chỗ cần cải tiến (tự soi CH Play & nạp hàng đợi)"),
        BotCommand("addtask", "Thêm 1 task lẻ vào hàng đợi"),
        BotCommand("backlog", "Xem hàng đợi task"),
        BotCommand("autopilot", "Bật / tắt tự động chạy hàng đợi"),
        BotCommand("pendinglessons", "Xem & duyệt bài học mới"),
        BotCommand("web", "Export bản chơi thử HTML5"),
        BotCommand("lint", "Kiểm tra tài liệu docs/ & ASSETS.md"),
        BotCommand("backup", "Sao lưu trạng thái & đẩy R2"),
        BotCommand("syncassets", "Đồng bộ kho asset với R2"),
        BotCommand("syncfactory", "Đồng bộ code xưởng & bài học với Git"),
        BotCommand("log", "Xem log chạy gần nhất"),
    ])


def main():
    token = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
    chat_id = os.environ.get("TELEGRAM_CHAT_ID", "").strip()
    if not token or not chat_id:
        raise SystemExit("Thiếu TELEGRAM_BOT_TOKEN hoặc TELEGRAM_CHAT_ID trong .env")
    app = Application.builder().token(token).post_init(post_init).build()
    only_me = filters.Chat(int(chat_id))
    for name, fn in [
        ("start", start),
        ("menu", menu),
        ("idea", idea_cmd),
        ("improve", improve_cmd),
        ("chplay", chplay_cmd),
        ("status", status),
        ("backlog", show),
        ("addtask", addtask),
        ("autopilot", autopilot_toggle_cmd),
        ("approve", approve),
        ("reject", reject),
        ("pendinglessons", pendinglessons),
        ("approvelesson", approvelesson),
        ("rejectlesson", rejectlesson),
        ("lint", lint),
        ("web", web),
        ("backup", backup),
        ("syncassets", syncassets),
        ("syncfactory", syncfactory),
        ("log", log),
    ]:
        app.add_handler(CommandHandler(name, fn, filters=only_me))
    app.add_handler(CallbackQueryHandler(on_callback))
    app.add_handler(MessageHandler(only_me & filters.TEXT & ~filters.COMMAND, handle_text))
    app.run_polling()


if __name__ == "__main__":
    main()
