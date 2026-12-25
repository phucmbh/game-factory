"""Entrypoint Telegram Bot: xử lý lệnh và nút bấm (chỉ trả lời đúng TELEGRAM_CHAT_ID)."""
import asyncio
import os

from telegram import BotCommand, InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.ext import (
    Application,
    CallbackQueryHandler,
    CommandHandler,
    ContextTypes,
    MessageHandler,
    filters,
)

import orchestrator as o
from core import telegram_ui as ui

# Khoá đơn giản trong bộ nhớ process: chặn bấm nút / gõ lệnh trùng khi 1 thao tác
# nặng (cùng tên) đang chạy — tránh 2 thread cùng đụng vào 1 file trạng thái/git repo.
_BUSY_OPS = set()

PROMPTS = {
    "idea": (
        "💡 <b>Nhập ý tưởng game của bạn</b> (chỉ cần 1–2 câu, AI sẽ tự soi CH Play, tham khảo game cùng thể loại và lên lộ trình trọn bộ):",
        "VD: Game 2D thời xưa solo đánh quái thăng cấp qua màn",
    ),
    "idea_edit": (
        "✏️ <b>Nhập nội dung muốn sửa / bổ sung vào bản thiết kế:</b>",
        "VD: Thêm vũ khí cung tên và boss rồng ở màn 3...",
    ),
    "improve": (
        "✨ <b>Bạn muốn cải tiến ở đâu?</b> (Xưởng sẽ tự lên CH Play đọc review game cùng thể loại và gửi bản đề xuất về đây để bạn duyệt):",
        "VD: Cải tiến gameplay đánh boss và giao diện HUD cho gọn",
    ),
    "improve_edit": (
        "✏️ <b>Nhập nội dung muốn sửa / bổ sung vào đề xuất cải tiến:</b>",
        "VD: Bỏ task làm lại menu, thêm hiệu ứng rung màn hình...",
    ),
    "addtask": (
        "➕ <b>Nhập việc cần thêm vào hàng đợi</b> (không cần ghi tên file):",
        "VD: Giảm tốc độ đạn của boss đi 30% và thêm âm thanh",
    ),
    "chplay": (
        "📱 <b>Nhập tên game, thể loại hoặc dán link CH Play:</b>",
        "VD: Survivor.io hoặc game 2d kiếm hiệp đánh quái",
    ),
}


async def _ask_input(msg, c, mode):
    c.user_data["awaiting"] = mode
    prompt_html, placeholder = PROMPTS[mode]
    await msg.reply_text(prompt_html, parse_mode="HTML", reply_markup=ui.force_reply(placeholder))


async def _do_draft_gdd(msg, idea_text="", feedback=""):
    if "draft_gdd" in _BUSY_OPS:
        return await msg.reply_text("⏳ Đang soạn GDD rồi, đợi xong đã nhé.")
    _BUSY_OPS.add("draft_gdd")
    st = await msg.reply_text("🧠 Game Director đang cào review CH Play, phân tích game tham khảo, viết GDD + docs/ và lập lộ trình 10–14 task...")
    try:
        gdd_md, docs, tasks = await asyncio.to_thread(o.draft_gdd, idea_text, feedback)
        text, kb = ui.gdd_preview_view(gdd_md, docs, tasks)
        await st.delete()
        await msg.reply_text(text, parse_mode="HTML", reply_markup=kb)
    except Exception as e:
        await st.edit_text(f"❌ Soạn GDD lỗi: {type(e).__name__}: {str(e)[:400]}")
    finally:
        _BUSY_OPS.discard("draft_gdd")


async def _do_improve(msg, focus_area="", feedback=""):
    if "improve" in _BUSY_OPS:
        return await msg.reply_text("⏳ Đang soạn đề xuất cải tiến rồi, đợi xong đã nhé.")
    _BUSY_OPS.add("improve")
    st = await msg.reply_text("✨ Đang tự đọc GDD, lên CH Play tổng hợp review và soạn đề xuất cải tiến chờ bạn duyệt...")
    try:
        draft = await asyncio.to_thread(o.improve_from_playstore, focus_area, feedback)
        text, kb = ui.improve_preview_view(draft)
        await st.delete()
        await msg.reply_text(text, parse_mode="HTML", reply_markup=kb)
    except Exception as e:
        await st.edit_text(f"❌ Soạn đề xuất cải tiến lỗi: {type(e).__name__}: {str(e)[:400]}")
    finally:
        _BUSY_OPS.discard("improve")


async def _do_playstore(msg, query):
    st = await msg.reply_text("📱 Đang tìm game trên CH Play, đọc review người chơi và tổng hợp điểm cải tiến...")
    try:
        rep = await asyncio.to_thread(o.analyze_playstore, query)
        text, kb = ui.playstore_report_view(rep)
        await st.delete()
        await msg.reply_text(text, parse_mode="HTML", reply_markup=kb)
    except Exception as e:
        await st.edit_text(f"❌ Phân tích CH Play lỗi: {type(e).__name__}: {str(e)[:400]}")


async def _do_add_task(msg, raw_text):
    title, _, files = raw_text.partition("|")
    if not title.strip():
        return await msg.reply_text("Vui lòng nhập mô tả việc cần làm.")
    tid = o.add_task(title.strip(), [f.strip() for f in files.split(",") if f.strip()])
    if ui.autopilot_on():
        await asyncio.to_thread(ui.wake_autopilot)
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
        f"✅ Đã đưa vào hàng đợi <code>{ui.esc(tid)}</code>: <b>{ui.esc(title.strip())}</b>{note}",
        parse_mode="HTML",
        reply_markup=kb,
    )


async def menu(u: Update, c: ContextTypes.DEFAULT_TYPE):
    c.user_data.pop("awaiting", None)
    await u.message.reply_text(ui.dashboard_html(), parse_mode="HTML", reply_markup=ui.main_menu_markup())


async def start(u: Update, c: ContextTypes.DEFAULT_TYPE):
    c.user_data.pop("awaiting", None)
    await u.message.reply_text("✨ Đã bật thanh phím nhanh ở dưới.", reply_markup=ui.QUICK_KB)
    await menu(u, c)


async def status(u: Update, c: ContextTypes.DEFAULT_TYPE):
    await u.message.reply_text(ui.dashboard_html(), parse_mode="HTML", reply_markup=ui.main_menu_markup())


async def show(u: Update, c: ContextTypes.DEFAULT_TYPE):
    text, kb = ui.backlog_view()
    await u.message.reply_text(text, parse_mode="HTML", reply_markup=kb)


async def idea_cmd(u: Update, c: ContextTypes.DEFAULT_TYPE):
    raw = " ".join(c.args).strip()
    await (_do_draft_gdd(u.message, idea_text=raw) if raw else _ask_input(u.message, c, "idea"))


async def improve_cmd(u: Update, c: ContextTypes.DEFAULT_TYPE):
    raw = " ".join(c.args).strip()
    await (_do_improve(u.message, raw) if raw else _ask_input(u.message, c, "improve"))


async def chplay_cmd(u: Update, c: ContextTypes.DEFAULT_TYPE):
    raw = " ".join(c.args).strip()
    await (_do_playstore(u.message, raw) if raw else _ask_input(u.message, c, "chplay"))


async def addtask(u: Update, c: ContextTypes.DEFAULT_TYPE):
    raw = " ".join(c.args).strip()
    await (_do_add_task(u.message, raw) if raw else _ask_input(u.message, c, "addtask"))


async def autopilot_toggle_cmd(u: Update, c: ContextTypes.DEFAULT_TYPE):
    msg = await asyncio.to_thread(ui.stop_autopilot if ui.autopilot_on() else ui.start_autopilot)
    await u.message.reply_text(msg, reply_markup=ui.main_menu_markup())


async def approve(u: Update, c: ContextTypes.DEFAULT_TYPE):
    ok = bool(c.args) and o.set_status(c.args[0].upper(), "pending")
    if ok and ui.autopilot_on():
        await asyncio.to_thread(ui.wake_autopilot)
    await u.message.reply_text("✅ Đã đưa vào hàng đợi." if ok else "Cú pháp: /approve T001")


async def reject(u: Update, c: ContextTypes.DEFAULT_TYPE):
    ok = bool(c.args) and o.set_status(c.args[0].upper(), "rejected")
    await u.message.reply_text("🗑️ Đã bỏ qua task." if ok else "Cú pháp: /reject T001")


async def pendinglessons(u: Update, c: ContextTypes.DEFAULT_TYPE):
    text, kb = ui.lessons_view()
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


async def test_cmd(u: Update, c: ContextTypes.DEFAULT_TYPE):
    if "test" in _BUSY_OPS:
        return await u.message.reply_text("⏳ Test đang chạy rồi, đợi xong đã nhé.")
    _BUSY_OPS.add("test")
    try:
        await u.message.reply_text("🧪 Đang kéo code mới nhất từ auto-dev, chạy Godot Quality Gate, chụp ảnh & export Web...")
        await asyncio.to_thread(o.test_and_preview, False)
    finally:
        _BUSY_OPS.discard("test")


async def web(u: Update, c: ContextTypes.DEFAULT_TYPE):
    if "web" in _BUSY_OPS:
        return await u.message.reply_text("⏳ Export Web đang chạy rồi, đợi xong đã nhé.")
    _BUSY_OPS.add("web")
    try:
        await u.message.reply_text("🌐 Đang export bản Web (HTML5)...")
        tag = ""
        try:
            tag = await asyncio.to_thread(o.git, "rev-parse", "--short", "HEAD")
        except Exception:
            pass
        ok, info = await asyncio.to_thread(o.export_web, tag)
        await u.message.reply_text(f"🎮 Chơi thử Web: {info}" if ok else info[-3500:])
    finally:
        _BUSY_OPS.discard("web")


async def backup(u: Update, c: ContextTypes.DEFAULT_TYPE):
    if "backup" in _BUSY_OPS:
        return await u.message.reply_text("⏳ Backup đang chạy rồi, đợi xong đã nhé.")
    _BUSY_OPS.add("backup")
    try:
        zip_path, count, r2_key = await asyncio.to_thread(o.backup_now)
        try:
            caption = f"💾 Backup {count} file trạng thái/bài học." + (f"\nR2: {r2_key}" if r2_key else "")
            with open(zip_path, "rb") as f:
                await u.message.reply_document(document=f, filename=zip_path.name, caption=caption)
        finally:
            zip_path.unlink(missing_ok=True)
    finally:
        _BUSY_OPS.discard("backup")


async def syncassets(u: Update, c: ContextTypes.DEFAULT_TYPE):
    if "syncassets" in _BUSY_OPS:
        return await u.message.reply_text("⏳ Đồng bộ asset đang chạy rồi, đợi xong đã nhé.")
    _BUSY_OPS.add("syncassets")
    try:
        await u.message.reply_text("🔄 Đang đồng bộ kho asset với Cloudflare R2...")
        _, _, msg = await asyncio.to_thread(o.sync_assets_now)
        await u.message.reply_text(msg)
    finally:
        _BUSY_OPS.discard("syncassets")


async def syncfactory(u: Update, c: ContextTypes.DEFAULT_TYPE):
    if "syncfactory" in _BUSY_OPS:
        return await u.message.reply_text("⏳ Đồng bộ factory đang chạy rồi, đợi xong đã nhé.")
    _BUSY_OPS.add("syncfactory")
    try:
        await u.message.reply_text("🔁 Đang đồng bộ mã nguồn xưởng & LESSONS_LEARNED.md với GitHub...")
        _, msg = await asyncio.to_thread(o.sync_factory_repo)
        await u.message.reply_text(msg)
    finally:
        _BUSY_OPS.discard("syncfactory")


async def handle_text(u: Update, c: ContextTypes.DEFAULT_TYPE):
    text = (u.message.text or "").strip()
    ask_buttons = {"💡 Ý tưởng mới": "idea", "✨ Cải tiến game": "improve"}
    if text in ask_buttons:
        return await _ask_input(u.message, c, ask_buttons[text])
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
    if mode == "improve":
        return await _do_improve(u.message, focus_area=text)
    if mode == "improve_edit":
        return await _do_improve(u.message, feedback=text)
    if mode == "addtask":
        return await _do_add_task(u.message, text)
    if mode == "chplay":
        return await _do_playstore(u.message, text)

    await u.message.reply_text(
        "Bấm <b>💡 Ý tưởng mới</b> hoặc <b>✨ Cải tiến game</b> ở bên dưới nhé!",
        parse_mode="HTML",
        reply_markup=ui.main_menu_markup(),
    )


async def on_callback(u: Update, c: ContextTypes.DEFAULT_TYPE):
    q = u.callback_query
    if not q or not u.effective_chat or u.effective_chat.id != int(os.environ["TELEGRAM_CHAT_ID"].strip()):
        return
    await q.answer()
    data, msg = q.data or "", q.message

    if data.startswith("ask:"):
        mode = data.split(":", 1)[1]
        if mode in PROMPTS:
            return await _ask_input(msg, c, mode)
    elif data == "act:gdd_view":
        draft = o.get_pending_gdd()
        if not draft:
            await msg.reply_text("Không có bản thiết kế GDD nào đang chờ duyệt.", reply_markup=ui.main_menu_markup())
        else:
            text, kb = ui.gdd_preview_view(draft["gdd"], draft.get("docs", []), draft["tasks"])
            await msg.reply_text(text, parse_mode="HTML", reply_markup=kb)
    elif data == "gdd:approve":
        ok, res, _ = await asyncio.to_thread(o.approve_gdd)
        kb = InlineKeyboardMarkup([[
            InlineKeyboardButton("🚀 Bật Autopilot ngay", callback_data="ap:start"),
            InlineKeyboardButton("📝 Xem hàng đợi", callback_data="act:backlog"),
        ]]) if ok else ui.main_menu_markup()
        await msg.reply_text(f"✅ {res}\n\nBấm 🚀 Bật Autopilot khi bạn sẵn sàng cho xưởng chạy." if ok else res, reply_markup=kb)
    elif data == "gdd:discard":
        o.discard_gdd()
        await msg.reply_text("🗑️ Đã hủy bản nháp GDD.", reply_markup=ui.main_menu_markup())
    elif data == "act:imp_view":
        draft = o.get_pending_improve()
        if not draft:
            await msg.reply_text("Không có đề xuất cải tiến nào đang chờ duyệt.", reply_markup=ui.main_menu_markup())
        else:
            text, kb = ui.improve_preview_view(draft)
            await msg.reply_text(text, parse_mode="HTML", reply_markup=kb)
    elif data == "imp:approve":
        ok, res, _ = await asyncio.to_thread(o.approve_improve)
        kb = InlineKeyboardMarkup([[
            InlineKeyboardButton("🚀 Bật Autopilot ngay", callback_data="ap:start"),
            InlineKeyboardButton("📝 Xem hàng đợi", callback_data="act:backlog"),
        ]]) if ok else ui.main_menu_markup()
        await msg.reply_text(f"✅ {res}\n\nBấm 🚀 Bật Autopilot khi bạn sẵn sàng cho xưởng chạy." if ok else res, reply_markup=kb)
    elif data == "imp:discard":
        o.discard_improve()
        await msg.reply_text("🗑️ Đã hủy đề xuất cải tiến.", reply_markup=ui.main_menu_markup())
    elif data == "ps:queue":
        ok, res, _ = await asyncio.to_thread(o.queue_playstore_tasks)
        if ok and ui.autopilot_on():
            await asyncio.to_thread(ui.wake_autopilot)
        await msg.reply_text(f"✅ {res}" if ok else res, reply_markup=ui.main_menu_markup())
    elif data == "ps:togdd":
        rep = o.get_playstore_report()
        if not rep:
            await msg.reply_text("Chưa có báo cáo CH Play nào.", reply_markup=ui.main_menu_markup())
        else:
            brief = (
                f"Làm game lấy cảm hứng từ '{rep['query']}', khắc phục triệt để các điểm người chơi CH Play chê:\n"
                f"- Gameplay: {'; '.join(rep.get('gameplay', []))}\n"
                f"- Đồ họa: {'; '.join(rep.get('graphics', []))}\n"
                f"- UI: {'; '.join(rep.get('ui', []))}"
            )
            await _do_draft_gdd(msg, idea_text=brief)
    elif data == "ap:start":
        await msg.reply_text(await asyncio.to_thread(ui.start_autopilot), reply_markup=ui.main_menu_markup())
    elif data == "ap:stop":
        await msg.reply_text(await asyncio.to_thread(ui.stop_autopilot), reply_markup=ui.main_menu_markup())
    elif data in ("act:menu", "act:status"):
        await msg.reply_text(ui.dashboard_html(), parse_mode="HTML", reply_markup=ui.main_menu_markup())
    elif data == "act:backlog":
        text, kb = ui.backlog_view()
        await msg.reply_text(text, parse_mode="HTML", reply_markup=kb)
    elif data == "act:lessons":
        text, kb = ui.lessons_view()
        await msg.reply_text(text, parse_mode="HTML", reply_markup=kb)
    elif data == "act:log":
        p = o.DATA / "cron.log"
        text = p.read_text(encoding="utf-8", errors="replace")[-3500:] if p.exists() else ""
        await msg.reply_text(text or "Chưa có log.")
    elif data == "act:lint":
        await msg.reply_text("🔍 Đang kiểm tra tài liệu...")
        await msg.reply_text((await asyncio.to_thread(o.lint_docs))[-4000:])
    elif data == "act:test":
        if "test" in _BUSY_OPS:
            await msg.reply_text("⏳ Test đang chạy rồi, đợi xong đã nhé.")
        else:
            _BUSY_OPS.add("test")
            try:
                await msg.reply_text("🧪 Đang kéo code mới nhất từ auto-dev, chạy Godot Quality Gate, chụp ảnh & export Web...")
                await asyncio.to_thread(o.test_and_preview, False)
            finally:
                _BUSY_OPS.discard("test")
    elif data == "act:web":
        if "web" in _BUSY_OPS:
            await msg.reply_text("⏳ Export Web đang chạy rồi, đợi xong đã nhé.")
        else:
            _BUSY_OPS.add("web")
            try:
                await msg.reply_text("🌐 Đang export bản Web (HTML5)...")
                tag = ""
                try:
                    tag = await asyncio.to_thread(o.git, "rev-parse", "--short", "HEAD")
                except Exception:
                    pass
                ok, info = await asyncio.to_thread(o.export_web, tag)
                await msg.reply_text(f"🎮 Chơi thử Web: {info}" if ok else info[-3500:])
            finally:
                _BUSY_OPS.discard("web")
    elif data == "act:backup":
        if "backup" in _BUSY_OPS:
            await msg.reply_text("⏳ Backup đang chạy rồi, đợi xong đã nhé.")
        else:
            _BUSY_OPS.add("backup")
            try:
                zip_path, count, r2_key = await asyncio.to_thread(o.backup_now)
                try:
                    caption = f"💾 Backup {count} file trạng thái/bài học." + (f"\nR2: {r2_key}" if r2_key else "")
                    with open(zip_path, "rb") as f:
                        await msg.reply_document(document=f, filename=zip_path.name, caption=caption)
                finally:
                    zip_path.unlink(missing_ok=True)
            finally:
                _BUSY_OPS.discard("backup")
    elif data == "act:syncassets":
        if "syncassets" in _BUSY_OPS:
            await msg.reply_text("⏳ Đồng bộ asset đang chạy rồi, đợi xong đã nhé.")
        else:
            _BUSY_OPS.add("syncassets")
            try:
                await msg.reply_text("🔄 Đang đồng bộ kho asset với Cloudflare R2...")
                _, _, res = await asyncio.to_thread(o.sync_assets_now)
                await msg.reply_text(res)
            finally:
                _BUSY_OPS.discard("syncassets")
    elif data == "act:syncfactory":
        if "syncfactory" in _BUSY_OPS:
            await msg.reply_text("⏳ Đồng bộ factory đang chạy rồi, đợi xong đã nhé.")
        else:
            _BUSY_OPS.add("syncfactory")
            try:
                await msg.reply_text("🔁 Đang đồng bộ mã nguồn xưởng & LESSONS_LEARNED.md với GitHub...")
                _, res = await asyncio.to_thread(o.sync_factory_repo)
                await msg.reply_text(res)
            finally:
                _BUSY_OPS.discard("syncfactory")
    elif data.startswith("task_ok:"):
        tid = data.split(":", 1)[1]
        ok = o.set_status(tid, "pending")
        if ok and ui.autopilot_on():
            await asyncio.to_thread(ui.wake_autopilot)
        await msg.reply_text(f"✅ Đã đưa {tid} vào hàng đợi." if ok else f"Không tìm thấy {tid}.")
        text, kb = ui.backlog_view()
        await msg.reply_text(text, parse_mode="HTML", reply_markup=kb)
    elif data.startswith("task_no:"):
        tid = data.split(":", 1)[1]
        ok = o.set_status(tid, "rejected")
        await msg.reply_text(f"🗑️ Đã bỏ qua {tid}." if ok else f"Không tìm thấy {tid}.")
        text, kb = ui.backlog_view()
        await msg.reply_text(text, parse_mode="HTML", reply_markup=kb)
    elif data.startswith("les_ok:"):
        lid = data.split(":", 1)[1]
        ok, res = o.approve_pending(lid, o.LESSONS_PENDING, o.LESSONS_LEARNED, o.LESSONS_LOCK)
        if ok:
            _, sync_msg = await asyncio.to_thread(o.sync_factory_repo, f"lesson: {res}")
            res = f"{res}\n{sync_msg}"
        await msg.reply_text(res)
        text, kb = ui.lessons_view()
        await msg.reply_text(text, parse_mode="HTML", reply_markup=kb)
    elif data.startswith("les_no:"):
        lid = data.split(":", 1)[1]
        _, res = o.reject_pending(lid, o.LESSONS_PENDING, o.LESSONS_LOCK)
        await msg.reply_text(res)
        text, kb = ui.lessons_view()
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
        BotCommand("test", "Test & Export Web bản mới nhất trên auto-dev"),
        BotCommand("pendinglessons", "Xem & duyệt bài học mới"),
        BotCommand("web", "Export bản chơi thử HTML5"),
        BotCommand("lint", "Kiểm tra tài liệu docs/ & ASSETS.md"),
        BotCommand("backup", "Sao lưu trạng thái & đẩy R2"),
        BotCommand("syncassets", "Đồng bộ kho asset với R2"),
        BotCommand("syncfactory", "Đồng bộ code xưởng & bài học với Git"),
        BotCommand("log", "Xem log chạy gần nhất"),
    ])
    # Tự phục hồi: nếu cờ autopilot.on còn bật (do bot vừa restart/VPS vừa reboot)
    # nhưng chưa có tiến trình nào thực sự chạy nền, tự khởi động lại worker.
    if ui.autopilot_on():
        woke = await asyncio.to_thread(ui.wake_autopilot)
        if woke:
            chat_id = os.environ.get("TELEGRAM_CHAT_ID", "").strip()
            if chat_id:
                try:
                    await app.bot.send_message(
                        chat_id=int(chat_id),
                        text="🔄 Bot vừa khởi động lại — Autopilot đang bật nên đã tự phục hồi tiến trình chạy nền.",
                    )
                except Exception:
                    pass


def main():
    token = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
    chat_id = os.environ.get("TELEGRAM_CHAT_ID", "").strip()
    if not token or not chat_id:
        raise SystemExit("Thiếu TELEGRAM_BOT_TOKEN hoặc TELEGRAM_CHAT_ID trong .env")
    app = Application.builder().token(token).post_init(post_init).build()
    only_me = filters.Chat(int(chat_id))
    for name, fn in [
        ("start", start), ("menu", menu), ("idea", idea_cmd), ("improve", improve_cmd),
        ("chplay", chplay_cmd), ("status", status), ("backlog", show), ("addtask", addtask),
        ("autopilot", autopilot_toggle_cmd), ("approve", approve), ("reject", reject),
        ("pendinglessons", pendinglessons), ("approvelesson", approvelesson),
        ("rejectlesson", rejectlesson), ("lint", lint), ("test", test_cmd), ("web", web), ("backup", backup),
        ("syncassets", syncassets), ("syncfactory", syncfactory), ("log", log),
    ]:
        app.add_handler(CommandHandler(name, fn, filters=only_me))
    app.add_handler(CallbackQueryHandler(on_callback))
    app.add_handler(MessageHandler(only_me & filters.TEXT & ~filters.COMMAND, handle_text))
    app.run_polling()


if __name__ == "__main__":
    main()
