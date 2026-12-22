"""Bot điều khiển: chỉ trả lời đúng TELEGRAM_CHAT_ID."""
import asyncio
import os

from telegram import Update
from telegram.ext import Application, CommandHandler, ContextTypes, filters

import orchestrator as o


async def status(u: Update, c: ContextTypes.DEFAULT_TYPE):
    await u.message.reply_text(o.status())


async def show(u, c):
    with o.backlog() as tasks:
        lines = [f"{t['id']} [{t['status']}] {t['title']}" for t in tasks if t["status"] not in ("done", "rejected")]
    await u.message.reply_text("\n".join(lines)[-4000:] or "Không còn task mở.")


async def addtask(u, c):
    title, _, files = " ".join(c.args).partition("|")
    if not title.strip():
        return await u.message.reply_text("Cú pháp: /addtask Tiêu đề | scripts/a.gd, scenes/a.tscn")
    tid = o.add_task(title.strip(), [f.strip() for f in files.split(",") if f.strip()])
    await u.message.reply_text(f"Đã thêm {tid}")


async def approve(u, c):
    """Dùng cho cả task đề xuất và task blocked muốn chạy lại."""
    ok = bool(c.args) and o.set_status(c.args[0].upper(), "pending")
    await u.message.reply_text("OK" if ok else "Cú pháp: /approve T001")


async def reject(u, c):
    """Bỏ qua task đề xuất sai hoặc task kẹt không muốn làm nữa."""
    ok = bool(c.args) and o.set_status(c.args[0].upper(), "rejected")
    await u.message.reply_text("Đã bỏ qua task." if ok else "Cú pháp: /reject T001")


async def pendinglessons(u, c):
    items = o.list_pending(o.LESSONS_PENDING)
    if not items:
        return await u.message.reply_text("Không có bài học nào chờ duyệt.")
    lines = [
        f"{l['id']} [{l['group']}] {l['title']}\n  keys: {', '.join(l['keys'])}\n  {' '.join(l['body'])}"
        for l in items
    ]
    await u.message.reply_text("\n\n".join(lines)[-4000:])


async def approvelesson(u, c):
    if not c.args:
        return await u.message.reply_text("Cú pháp: /approvelesson P1A2B3")
    ok, msg = o.approve_pending(c.args[0], o.LESSONS_PENDING, o.LESSONS_LEARNED, o.LESSONS_LOCK)
    if ok:
        _, sync_msg = await asyncio.to_thread(o.sync_factory_repo, f"lesson: {msg}")
        msg = f"{msg}\n{sync_msg}"
    await u.message.reply_text(msg)


async def rejectlesson(u, c):
    if not c.args:
        return await u.message.reply_text("Cú pháp: /rejectlesson P1A2B3")
    _, msg = o.reject_pending(c.args[0], o.LESSONS_PENDING, o.LESSONS_LOCK)
    await u.message.reply_text(msg)


async def log(u, c):
    p = o.DATA / "cron.log"
    text = p.read_text(encoding="utf-8", errors="replace")[-3500:] if p.exists() else ""
    await u.message.reply_text(text or "Chưa có log.")


async def lint(u, c):
    await u.message.reply_text("Đang kiểm tra tài liệu...")
    report = await asyncio.to_thread(o.lint_docs)
    await u.message.reply_text(report[-4000:])


async def web(u, c):
    await u.message.reply_text("Đang export bản Web (HTML5)...")
    tag = ""
    try:
        tag = await asyncio.to_thread(o.git, "rev-parse", "--short", "HEAD")
    except Exception:
        pass
    ok, info = await asyncio.to_thread(o.export_web, tag)
    await u.message.reply_text(f"Chơi thử Web: {info}" if ok else info[-3500:])


async def backup(u, c):
    zip_path, count, r2_key = await asyncio.to_thread(o.backup_now)
    try:
        caption = f"Backup {count} file trạng thái/bài học." + (f"\nR2: {r2_key}" if r2_key else "")
        with open(zip_path, "rb") as f:
            await u.message.reply_document(document=f, filename=zip_path.name, caption=caption)
    finally:
        zip_path.unlink(missing_ok=True)


async def syncassets(u, c):
    await u.message.reply_text("Đang đồng bộ kho asset với Cloudflare R2...")
    _, _, msg = await asyncio.to_thread(o.sync_assets_now)
    await u.message.reply_text(msg)


async def syncfactory(u, c):
    await u.message.reply_text("Đang đồng bộ mã nguồn xưởng & LESSONS_LEARNED.md với GitHub...")
    _, msg = await asyncio.to_thread(o.sync_factory_repo)
    await u.message.reply_text(msg)


def main():
    token = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
    chat_id = os.environ.get("TELEGRAM_CHAT_ID", "").strip()
    if not token or not chat_id:
        raise SystemExit("Thiếu TELEGRAM_BOT_TOKEN hoặc TELEGRAM_CHAT_ID trong .env")
    app = Application.builder().token(token).build()
    only_me = filters.Chat(int(chat_id))
    for name, fn in [
        ("status", status),
        ("backlog", show),
        ("addtask", addtask),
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
    app.run_polling()


if __name__ == "__main__":
    main()
