"""Bot điều khiển có giao diện nút bấm Inline: chỉ trả lời đúng TELEGRAM_CHAT_ID."""
import asyncio
import os
import subprocess
import sys

from telegram import (
    BotCommand,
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
        ["📋 Bảng điều khiển", "📊 Trạng thái"],
        ["📝 Backlog", "▶️ Chạy 1 task"],
        ["🧠 Bài học", "🌐 Web Preview"],
    ],
    resize_keyboard=True,
)


def main_menu_markup():
    return InlineKeyboardMarkup([
        [
            InlineKeyboardButton("📊 Trạng thái", callback_data="act:status"),
            InlineKeyboardButton("📝 Backlog", callback_data="act:backlog"),
            InlineKeyboardButton("▶️ Chạy 1 task", callback_data="act:run"),
        ],
        [
            InlineKeyboardButton("🧠 Bài học chờ duyệt", callback_data="act:lessons"),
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
    ])


def _backlog_view():
    with o.backlog() as tasks:
        open_tasks = [t for t in tasks if t["status"] not in ("done", "rejected")]
    if not open_tasks:
        return "Không còn task mở.\nThêm task: /addtask Tiêu đề | scripts/a.gd, scenes/a.tscn", main_menu_markup()
    lines = [f"{t['id']} [{t['status']}] {t['title']}" for t in open_tasks]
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
        InlineKeyboardButton("🔄 Làm mới", callback_data="act:backlog"),
        InlineKeyboardButton("🏠 Menu", callback_data="act:menu"),
    ])
    return "\n".join(lines)[-4000:], InlineKeyboardMarkup(rows)


def _lessons_view():
    items = o.list_pending(o.LESSONS_PENDING)
    if not items:
        return "Không có bài học nào chờ duyệt.", main_menu_markup()
    lines = [
        f"{l['id']} [{l['group']}] {l['title']}\n  keys: {', '.join(l['keys'])}\n  {' '.join(l['body'])}"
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
    return "\n\n".join(lines)[-4000:], InlineKeyboardMarkup(rows)


def _is_running():
    o.DATA.mkdir(parents=True, exist_ok=True)
    lock_file = str(o.DATA / "run.lock")
    return subprocess.run(["flock", "-n", lock_file, "true"], capture_output=True).returncode != 0


def _status_text():
    state = "🟢 Đang chạy 1 chu kỳ..." if _is_running() else "⚪ Đang rảnh"
    return f"⚙️ Trạng thái máy: {state}\n{o.status()}"


def _trigger_run():
    """Chạy 1 chu kỳ orchestrator.py run có khóa flock -n (không chặn bot)."""
    o.DATA.mkdir(parents=True, exist_ok=True)
    lock_file = str(o.DATA / "run.lock")
    log_file = o.DATA / "cron.log"
    check = subprocess.run(["flock", "-n", lock_file, "true"], capture_output=True)
    if check.returncode != 0:
        return False, "Đang có 1 chu kỳ chạy sẵn rồi, vui lòng đợi xong."
    with open(log_file, "a", encoding="utf-8") as lf:
        subprocess.Popen(
            ["flock", "-n", lock_file, sys.executable, str(o.APP / "orchestrator.py"), "run"],
            cwd=str(o.APP),
            stdout=lf,
            stderr=subprocess.STDOUT,
            start_new_session=True,
        )
    return True, "Đã kích chạy 1 chu kỳ. Kết quả sẽ tự báo về Telegram khi xong."


async def _reply(msg, text, reply_markup=None):
    await msg.reply_text(text, reply_markup=reply_markup)


async def menu(u: Update, c: ContextTypes.DEFAULT_TYPE):
    text = f"🏭 Xưởng Game Tự Động\n{_status_text()}\n\nThêm task mới:\n/addtask Tiêu đề | scripts/a.gd, scenes/a.tscn"
    await u.message.reply_text(text, reply_markup=main_menu_markup())


async def start(u: Update, c: ContextTypes.DEFAULT_TYPE):
    await u.message.reply_text("Đã bật thanh phím nhanh ở dưới.", reply_markup=QUICK_KB)
    await menu(u, c)


async def status(u: Update, c: ContextTypes.DEFAULT_TYPE):
    await _reply(u.message, _status_text(), main_menu_markup())


async def show(u: Update, c: ContextTypes.DEFAULT_TYPE):
    text, kb = _backlog_view()
    await _reply(u.message, text, kb)


async def addtask(u: Update, c: ContextTypes.DEFAULT_TYPE):
    title, _, files = " ".join(c.args).partition("|")
    if not title.strip():
        return await _reply(u.message, "Cú pháp: /addtask Tiêu đề | scripts/a.gd, scenes/a.tscn")
    tid = o.add_task(title.strip(), [f.strip() for f in files.split(",") if f.strip()])
    kb = InlineKeyboardMarkup([[
        InlineKeyboardButton("▶️ Chạy ngay", callback_data="act:run"),
        InlineKeyboardButton("📝 Xem Backlog", callback_data="act:backlog"),
    ]])
    await _reply(u.message, f"Đã thêm {tid}: {title.strip()}", kb)


async def approve(u: Update, c: ContextTypes.DEFAULT_TYPE):
    """Dùng cho cả task đề xuất và task blocked muốn chạy lại."""
    ok = bool(c.args) and o.set_status(c.args[0].upper(), "pending")
    await _reply(u.message, "OK" if ok else "Cú pháp: /approve T001")


async def reject(u: Update, c: ContextTypes.DEFAULT_TYPE):
    """Bỏ qua task đề xuất sai hoặc task kẹt không muốn làm nữa."""
    ok = bool(c.args) and o.set_status(c.args[0].upper(), "rejected")
    await _reply(u.message, "Đã bỏ qua task." if ok else "Cú pháp: /reject T001")


async def pendinglessons(u: Update, c: ContextTypes.DEFAULT_TYPE):
    text, kb = _lessons_view()
    await _reply(u.message, text, kb)


async def approvelesson(u: Update, c: ContextTypes.DEFAULT_TYPE):
    if not c.args:
        return await _reply(u.message, "Cú pháp: /approvelesson P1A2B3")
    ok, msg = o.approve_pending(c.args[0], o.LESSONS_PENDING, o.LESSONS_LEARNED, o.LESSONS_LOCK)
    if ok:
        _, sync_msg = await asyncio.to_thread(o.sync_factory_repo, f"lesson: {msg}")
        msg = f"{msg}\n{sync_msg}"
    await _reply(u.message, msg)


async def rejectlesson(u: Update, c: ContextTypes.DEFAULT_TYPE):
    if not c.args:
        return await _reply(u.message, "Cú pháp: /rejectlesson P1A2B3")
    _, msg = o.reject_pending(c.args[0], o.LESSONS_PENDING, o.LESSONS_LOCK)
    await _reply(u.message, msg)


async def run_cmd(u: Update, c: ContextTypes.DEFAULT_TYPE):
    _, msg = await asyncio.to_thread(_trigger_run)
    await _reply(u.message, msg)


async def log(u: Update, c: ContextTypes.DEFAULT_TYPE):
    p = o.DATA / "cron.log"
    text = p.read_text(encoding="utf-8", errors="replace")[-3500:] if p.exists() else ""
    await _reply(u.message, text or "Chưa có log.")


async def lint(u: Update, c: ContextTypes.DEFAULT_TYPE):
    await _reply(u.message, "Đang kiểm tra tài liệu...")
    report = await asyncio.to_thread(o.lint_docs)
    await _reply(u.message, report[-4000:])


async def web(u: Update, c: ContextTypes.DEFAULT_TYPE):
    await _reply(u.message, "Đang export bản Web (HTML5)...")
    tag = ""
    try:
        tag = await asyncio.to_thread(o.git, "rev-parse", "--short", "HEAD")
    except Exception:
        pass
    ok, info = await asyncio.to_thread(o.export_web, tag)
    await _reply(u.message, f"Chơi thử Web: {info}" if ok else info[-3500:])


async def backup(u: Update, c: ContextTypes.DEFAULT_TYPE):
    zip_path, count, r2_key = await asyncio.to_thread(o.backup_now)
    try:
        caption = f"Backup {count} file trạng thái/bài học." + (f"\nR2: {r2_key}" if r2_key else "")
        with open(zip_path, "rb") as f:
            await u.message.reply_document(document=f, filename=zip_path.name, caption=caption)
    finally:
        zip_path.unlink(missing_ok=True)


async def syncassets(u: Update, c: ContextTypes.DEFAULT_TYPE):
    await _reply(u.message, "Đang đồng bộ kho asset với Cloudflare R2...")
    _, _, msg = await asyncio.to_thread(o.sync_assets_now)
    await _reply(u.message, msg)


async def syncfactory(u: Update, c: ContextTypes.DEFAULT_TYPE):
    await _reply(u.message, "Đang đồng bộ mã nguồn xưởng & LESSONS_LEARNED.md với GitHub...")
    _, msg = await asyncio.to_thread(o.sync_factory_repo)
    await _reply(u.message, msg)


async def quick_button(u: Update, c: ContextTypes.DEFAULT_TYPE):
    text = (u.message.text or "").strip()
    actions = {
        "📋 Bảng điều khiển": menu,
        "📊 Trạng thái": status,
        "📝 Backlog": show,
        "▶️ Chạy 1 task": run_cmd,
        "🧠 Bài học": pendinglessons,
        "🌐 Web Preview": web,
    }
    fn = actions.get(text)
    if fn:
        await fn(u, c)


async def on_callback(u: Update, c: ContextTypes.DEFAULT_TYPE):
    q = u.callback_query
    allowed_id = int(os.environ["TELEGRAM_CHAT_ID"].strip())
    if not q or not u.effective_chat or u.effective_chat.id != allowed_id:
        return
    await q.answer()
    data = q.data or ""
    msg = q.message

    if data == "act:menu":
        text = f"🏭 Xưởng Game Tự Động\n{_status_text()}\n\nThêm task mới:\n/addtask Tiêu đề | scripts/a.gd, scenes/a.tscn"
        await msg.reply_text(text, reply_markup=main_menu_markup())
    elif data == "act:status":
        await msg.reply_text(_status_text(), reply_markup=main_menu_markup())
    elif data == "act:backlog":
        text, kb = _backlog_view()
        await msg.reply_text(text, reply_markup=kb)
    elif data == "act:lessons":
        text, kb = _lessons_view()
        await msg.reply_text(text, reply_markup=kb)
    elif data == "act:run":
        _, res = await asyncio.to_thread(_trigger_run)
        await msg.reply_text(res)
    elif data == "act:log":
        p = o.DATA / "cron.log"
        text = p.read_text(encoding="utf-8", errors="replace")[-3500:] if p.exists() else ""
        await msg.reply_text(text or "Chưa có log.")
    elif data == "act:lint":
        await msg.reply_text("Đang kiểm tra tài liệu...")
        report = await asyncio.to_thread(o.lint_docs)
        await msg.reply_text(report[-4000:])
    elif data == "act:web":
        await msg.reply_text("Đang export bản Web (HTML5)...")
        tag = ""
        try:
            tag = await asyncio.to_thread(o.git, "rev-parse", "--short", "HEAD")
        except Exception:
            pass
        ok, info = await asyncio.to_thread(o.export_web, tag)
        await msg.reply_text(f"Chơi thử Web: {info}" if ok else info[-3500:])
    elif data == "act:backup":
        zip_path, count, r2_key = await asyncio.to_thread(o.backup_now)
        try:
            caption = f"Backup {count} file trạng thái/bài học." + (f"\nR2: {r2_key}" if r2_key else "")
            with open(zip_path, "rb") as f:
                await msg.reply_document(document=f, filename=zip_path.name, caption=caption)
        finally:
            zip_path.unlink(missing_ok=True)
    elif data == "act:syncassets":
        await msg.reply_text("Đang đồng bộ kho asset với Cloudflare R2...")
        _, _, res = await asyncio.to_thread(o.sync_assets_now)
        await msg.reply_text(res)
    elif data == "act:syncfactory":
        await msg.reply_text("Đang đồng bộ mã nguồn xưởng & LESSONS_LEARNED.md với GitHub...")
        _, res = await asyncio.to_thread(o.sync_factory_repo)
        await msg.reply_text(res)
    elif data.startswith("task_ok:"):
        tid = data.split(":", 1)[1]
        ok = o.set_status(tid, "pending")
        await msg.reply_text(f"Đã duyệt {tid} -> pending." if ok else f"Không tìm thấy {tid}.")
        text, kb = _backlog_view()
        await msg.reply_text(text, reply_markup=kb)
    elif data.startswith("task_no:"):
        tid = data.split(":", 1)[1]
        ok = o.set_status(tid, "rejected")
        await msg.reply_text(f"Đã bỏ qua {tid}." if ok else f"Không tìm thấy {tid}.")
        text, kb = _backlog_view()
        await msg.reply_text(text, reply_markup=kb)
    elif data.startswith("les_ok:"):
        lid = data.split(":", 1)[1]
        ok, res = o.approve_pending(lid, o.LESSONS_PENDING, o.LESSONS_LEARNED, o.LESSONS_LOCK)
        if ok:
            _, sync_msg = await asyncio.to_thread(o.sync_factory_repo, f"lesson: {res}")
            res = f"{res}\n{sync_msg}"
        await msg.reply_text(res)
        text, kb = _lessons_view()
        await msg.reply_text(text, reply_markup=kb)
    elif data.startswith("les_no:"):
        lid = data.split(":", 1)[1]
        _, res = o.reject_pending(lid, o.LESSONS_PENDING, o.LESSONS_LOCK)
        await msg.reply_text(res)
        text, kb = _lessons_view()
        await msg.reply_text(text, reply_markup=kb)


async def post_init(app: Application):
    await app.bot.set_my_commands([
        BotCommand("start", "Mở bảng điều khiển & phím nhanh"),
        BotCommand("menu", "Hiện bảng điều khiển nút bấm"),
        BotCommand("status", "Xem tiến độ backlog"),
        BotCommand("backlog", "Xem task mở & duyệt nhanh"),
        BotCommand("addtask", "Thêm task: Tiêu đề | file1, file2"),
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
    app.add_handler(MessageHandler(only_me & filters.TEXT & ~filters.COMMAND, quick_button))
    app.run_polling()


if __name__ == "__main__":
    main()
