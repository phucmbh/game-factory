"""Bot điều khiển có giao diện thẻ HTML + nút bấm + ForceReply: chỉ trả lời đúng TELEGRAM_CHAT_ID."""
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
        ["💡 Ý tưởng mới", "➕ Thêm task"],
        ["📋 Bảng điều khiển", "▶️ Chạy 1 task"],
        ["📝 Backlog", "🌐 Web Preview"],
    ],
    resize_keyboard=True,
)


def _esc(s):
    return html.escape(str(s or ""))


def _is_running():
    o.DATA.mkdir(parents=True, exist_ok=True)
    lock_file = str(o.DATA / "run.lock")
    return subprocess.run(["flock", "-n", lock_file, "true"], capture_output=True).returncode != 0


def _dashboard_html():
    state = "🟢 <b>Đang chạy 1 chu kỳ...</b>" if _is_running() else "⚪ <b>Đang rảnh</b>"
    pending_gdd = o.get_pending_gdd()
    gdd_line = "\n📝 <i>Có 1 bản nháp GDD đang chờ duyệt</i>" if pending_gdd else ""
    return (
        f"🏭 <b>XƯỞNG GAME TỰ ĐỘNG</b>\n"
        f"━━━━━━━━━━━━━━━\n"
        f"⚙️ Máy: {state}\n"
        f"📊 {_esc(o.status())}{gdd_line}\n\n"
        f"<i>Chọn nút bên dưới để thao tác nhanh — không cần gõ lệnh.</i>"
    )


def main_menu_markup():
    rows = [
        [
            InlineKeyboardButton("💡 Ý tưởng mới", callback_data="ask:idea"),
            InlineKeyboardButton("➕ Thêm task", callback_data="ask:addtask"),
        ],
        [
            InlineKeyboardButton("▶️ Chạy 1 task", callback_data="act:run"),
            InlineKeyboardButton("📝 Backlog", callback_data="act:backlog"),
            InlineKeyboardButton("📊 Trạng thái", callback_data="act:status"),
        ],
        [
            InlineKeyboardButton("🧠 Bài học", callback_data="act:lessons"),
            InlineKeyboardButton("🌐 Export Web", callback_data="act:web"),
            InlineKeyboardButton("🔍 Lint docs", callback_data="act:lint"),
        ],
        [
            InlineKeyboardButton("💾 Backup", callback_data="act:backup"),
            InlineKeyboardButton("🔄 Sync R2", callback_data="act:syncassets"),
            InlineKeyboardButton("🔁 Sync Git", callback_data="act:syncfactory"),
        ],
        [
            InlineKeyboardButton("📜 Xem Log", callback_data="act:log"),
        ],
    ]
    if o.get_pending_gdd():
        rows.insert(0, [InlineKeyboardButton("📄 Xem bản nháp GDD chờ duyệt", callback_data="act:gdd_view")])
    return InlineKeyboardMarkup(rows)


def _gdd_preview_view(gdd_md, tasks):
    task_lines = "\n".join(f"  {i + 1}. <b>{_esc(t['title'])}</b>" for i, t in enumerate(tasks))
    gdd_trim = gdd_md[:2400] + ("\n..." if len(gdd_md) > 2400 else "")
    text = (
        f"📄 <b>BẢN NHÁP GDD.md</b>\n"
        f"━━━━━━━━━━━━━━━\n"
        f"<pre>{_esc(gdd_trim)}</pre>\n\n"
        f"🗂 <b>Task khởi đầu ({len(tasks)}):</b>\n{task_lines}"
    )
    kb = InlineKeyboardMarkup([
        [InlineKeyboardButton("✅ Duyệt GDD & Nạp Task", callback_data="gdd:approve")],
        [
            InlineKeyboardButton("✏️ Sửa / Bổ sung", callback_data="ask:idea_edit"),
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
                InlineKeyboardButton("➕ Thêm task", callback_data="ask:addtask"),
            ],
            [InlineKeyboardButton("🏠 Bảng điều khiển", callback_data="act:menu")],
        ])
        return "📭 <b>Không còn task mở nào.</b>\nBấm <b>➕ Thêm task</b> hoặc <b>💡 Ý tưởng mới</b> để bắt đầu.", kb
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
    rows.append([
        InlineKeyboardButton("➕ Thêm task", callback_data="ask:addtask"),
        InlineKeyboardButton("▶️ Chạy 1 task", callback_data="act:run"),
    ])
    rows.append([
        InlineKeyboardButton("🔄 Làm mới", callback_data="act:backlog"),
        InlineKeyboardButton("🏠 Menu", callback_data="act:menu"),
    ])
    header = f"📝 <b>DANH SÁCH TASK MỞ ({len(open_tasks)})</b>\n━━━━━━━━━━━━━━━\n"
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


def _trigger_run():
    """Chạy 1 chu kỳ orchestrator.py run có khóa flock -n (không chặn bot)."""
    o.DATA.mkdir(parents=True, exist_ok=True)
    lock_file = str(o.DATA / "run.lock")
    log_file = o.DATA / "cron.log"
    check = subprocess.run(["flock", "-n", lock_file, "true"], capture_output=True)
    if check.returncode != 0:
        return False, "⏳ Đang có 1 chu kỳ chạy sẵn rồi, vui lòng đợi xong."
    with open(log_file, "a", encoding="utf-8") as lf:
        subprocess.Popen(
            ["flock", "-n", lock_file, sys.executable, str(o.APP / "orchestrator.py"), "run"],
            cwd=str(o.APP),
            stdout=lf,
            stderr=subprocess.STDOUT,
            start_new_session=True,
        )
    return True, "🚀 Đã kích chạy 1 chu kỳ! Kết quả (kèm ảnh + link Web) sẽ tự báo về Telegram khi xong."


async def _prompt_input(msg, c, mode, prompt_html, placeholder):
    c.user_data["awaiting"] = mode
    await msg.reply_text(
        prompt_html,
        parse_mode="HTML",
        reply_markup=ForceReply(selective=True, input_field_placeholder=placeholder[:64]),
    )


async def _do_draft_gdd(msg, idea_text="", feedback=""):
    status_msg = await msg.reply_text("🧠 Đang soạn bản thiết kế GDD.md & chia task đầu tiên...")
    try:
        gdd_md, tasks = await asyncio.to_thread(o.draft_gdd, idea_text, feedback)
        text, kb = _gdd_preview_view(gdd_md, tasks)
        await status_msg.delete()
        await msg.reply_text(text, parse_mode="HTML", reply_markup=kb)
    except Exception as e:
        await status_msg.edit_text(f"❌ Soạn GDD lỗi: {type(e).__name__}: {str(e)[:400]}")


async def _do_add_task(msg, raw_text):
    title, _, files = raw_text.partition("|")
    if not title.strip():
        return await msg.reply_text("Vui lòng nhập mô tả task cần làm.")
    tid = o.add_task(title.strip(), [f.strip() for f in files.split(",") if f.strip()])
    kb = InlineKeyboardMarkup([[
        InlineKeyboardButton("▶️ Chạy ngay", callback_data="act:run"),
        InlineKeyboardButton("➕ Thêm task nữa", callback_data="ask:addtask"),
        InlineKeyboardButton("📝 Backlog", callback_data="act:backlog"),
    ]])
    await msg.reply_text(
        f"✅ Đã thêm <code>{_esc(tid)}</code>: <b>{_esc(title.strip())}</b>",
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
            "💡 <b>Nhập ý tưởng game của bạn</b> (1–3 câu mô tả thể loại, cách chơi, phong cách):",
            "VD: Game 2D bắn máy bay dọc, ăn xu nâng cấp súng...",
        )
    await _do_draft_gdd(u.message, idea_text=raw)


async def addtask(u: Update, c: ContextTypes.DEFAULT_TYPE):
    raw = " ".join(c.args).strip()
    if not raw:
        return await _prompt_input(
            u.message, c, "addtask",
            "➕ <b>Nhập mô tả task cần làm</b> (không cần ghi tên file):",
            "VD: Thêm thanh máu và điểm số ở góc trên màn hình",
        )
    await _do_add_task(u.message, raw)


async def approve(u: Update, c: ContextTypes.DEFAULT_TYPE):
    ok = bool(c.args) and o.set_status(c.args[0].upper(), "pending")
    await u.message.reply_text("✅ OK" if ok else "Cú pháp: /approve T001")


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


async def run_cmd(u: Update, c: ContextTypes.DEFAULT_TYPE):
    _, msg = await asyncio.to_thread(_trigger_run)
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
            "💡 <b>Nhập ý tưởng game của bạn</b> (1–3 câu mô tả thể loại, cách chơi, phong cách):",
            "VD: Game 2D bắn máy bay dọc, ăn xu nâng cấp súng...",
        )
    if text == "➕ Thêm task":
        return await _prompt_input(
            u.message, c, "addtask",
            "➕ <b>Nhập mô tả task cần làm</b> (không cần ghi tên file):",
            "VD: Thêm thanh máu và điểm số ở góc trên màn hình",
        )
    quick = {
        "📋 Bảng điều khiển": menu,
        "📊 Trạng thái": status,
        "📝 Backlog": show,
        "▶️ Chạy 1 task": run_cmd,
        "🧠 Bài học": pendinglessons,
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

    await u.message.reply_text(
        "Bấm nút trên bảng điều khiển bên dưới (ví dụ <b>💡 Ý tưởng mới</b> hoặc <b>➕ Thêm task</b>) để bắt đầu nhé!",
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
            "💡 <b>Nhập ý tưởng game của bạn</b> (1–3 câu mô tả thể loại, cách chơi, phong cách):",
            "VD: Game 2D bắn máy bay dọc, ăn xu nâng cấp súng...",
        )
    elif data == "ask:idea_edit":
        await _prompt_input(
            msg, c, "idea_edit",
            "✏️ <b>Nhập nội dung muốn sửa / bổ sung vào GDD:</b>",
            "VD: Đổi sang màn hình ngang, thêm chế độ 2 mạng...",
        )
    elif data == "ask:addtask":
        await _prompt_input(
            msg, c, "addtask",
            "➕ <b>Nhập mô tả task cần làm</b> (không cần ghi tên file):",
            "VD: Thêm thanh máu và điểm số ở góc trên màn hình",
        )
    elif data == "act:gdd_view":
        draft = o.get_pending_gdd()
        if not draft:
            await msg.reply_text("Không có bản nháp GDD nào đang chờ duyệt.", reply_markup=main_menu_markup())
        else:
            text, kb = _gdd_preview_view(draft["gdd"], draft["tasks"])
            await msg.reply_text(text, parse_mode="HTML", reply_markup=kb)
    elif data == "gdd:approve":
        ok, res, _ = await asyncio.to_thread(o.approve_gdd)
        kb = InlineKeyboardMarkup([[
            InlineKeyboardButton("▶️ Chạy task đầu tiên ngay", callback_data="act:run"),
            InlineKeyboardButton("📝 Xem Backlog", callback_data="act:backlog"),
        ]]) if ok else main_menu_markup()
        await msg.reply_text(f"✅ {res}" if ok else res, reply_markup=kb)
    elif data == "gdd:discard":
        o.discard_gdd()
        await msg.reply_text("🗑️ Đã hủy bản nháp GDD.", reply_markup=main_menu_markup())
    elif data in ("act:menu", "act:status"):
        await msg.reply_text(_dashboard_html(), parse_mode="HTML", reply_markup=main_menu_markup())
    elif data == "act:backlog":
        text, kb = _backlog_view()
        await msg.reply_text(text, parse_mode="HTML", reply_markup=kb)
    elif data == "act:lessons":
        text, kb = _lessons_view()
        await msg.reply_text(text, parse_mode="HTML", reply_markup=kb)
    elif data == "act:run":
        _, res = await asyncio.to_thread(_trigger_run)
        await msg.reply_text(res)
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
        await msg.reply_text(f"✅ Đã duyệt {tid} -> pending." if ok else f"Không tìm thấy {tid}.")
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
        BotCommand("idea", "Nhập ý tưởng để AI tự viết GDD & task"),
        BotCommand("addtask", "Thêm task mới (chỉ cần mô tả)"),
        BotCommand("backlog", "Xem task mở & duyệt nhanh"),
        BotCommand("run", "Chạy ngay 1 chu kỳ"),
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
        ("status", status),
        ("backlog", show),
        ("addtask", addtask),
        ("approve", approve),
        ("reject", reject),
        ("run", run_cmd),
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
