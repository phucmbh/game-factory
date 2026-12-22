# Xưởng game tự động

## 1. Cài (hoặc dựng lại VPS mới trong 1 lệnh)
    unzip game-factory.zip -d game-factory && cd game-factory && sudo bash setup.sh
*(Mẹo dựng lại VPS mới trong 1 lệnh: đặt sẵn file `.env` và file khóa bí mật `deploy_key` vào cùng thư mục với `setup.sh` trước khi chạy — script sẽ tự cài, tự khôi phục `backlog.json` + `LESSONS_LEARNED.md` + `cc0-library/` từ Cloudflare R2, tự clone `GF_GAME_REPO` và bật luôn `gf-bot`.)*

## 2. Cấu hình Magpie (user factory)
    sudo -iu factory
    ~/.local/bin/magpie provider add        # xem cú pháp; Google dùng API key AI Studio
Tạo 3 routing group tên đúng: game-lead, game-worker, game-free
(`~/.local/bin/magpie group add "<tên>" models=nhà-cung-cấp/model,... routing=order`),
rồi `magpie groups` để chắc id là group/game-lead, group/game-worker, group/game-free.
aws-quick: chỉ 1 tài khoản.

## 3. Telegram, Tailscale Web Preview, Cloudflare R2 và GitHub
    nano /opt/game-factory/.env             # token bot, chat id, MAGPIE_GATEWAY_KEY, GF_WEB_URL, R2_* (nếu dùng)
    ssh-keygen -t ed25519                   # thêm khóa công khai (.pub) vào Settings -> Deploy keys (Allow write access) của repo game
    git config --global user.name "game-bot"; git config --global user.email "bot@example.com"
    ssh -T git@github.com                   # xác nhận host key một lần
    cd /opt/game-factory && venv/bin/python orchestrator.py init git@github.com:BAN/GAME.git
    exit
    sudo systemctl start gf-bot
Trên GitHub nên bật bảo vệ nhánh main.

Bật preview bản Web (HTML5) riêng tư qua Tailscale (có sẵn HTTPS + COOP/COEP từ `gf-web.service`):
    sudo tailscale serve --bg --set-path /play http://127.0.0.1:8085
Sau đó điền `GF_WEB_URL=https://<ten-vps>.<tailnet>.ts.net/play/` vào `/opt/game-factory/.env`.

## 4. Chạy tay
Sửa GDD.md trên nhánh auto-dev (và khai báo sẵn InputMap/Autoload trong project.godot nếu cần), gửi /addtask cho bot, rồi:
    sudo -iu factory sh -c 'cd /opt/game-factory && venv/bin/python orchestrator.py run'
Đạt khoảng 7/10 task thì bỏ dấu # trong /etc/cron.d/game-factory.

## Lưu ý
- Worker mặc định chạy bằng Aider (`GF_WORKER_MODE=aider` trong `.env`) để sửa diff chuẩn trên nhiều file; đổi sang `GF_WORKER_MODE=json` nếu muốn quay lại chế độ JSON thuần.
- /opt/game-factory/workspace bị reset về origin/auto-dev mỗi chu kỳ. Đừng sửa tay ở đó.
- Muốn chạy lại task blocked: /approve T00x. Muốn bỏ qua task đề xuất sai hoặc kẹt: /reject T00x.
- Tự học có duyệt: lỗi Godot lặp >= 2 lần (khi retry FAIL -> PASS) được đề xuất vào `data/LESSONS_PENDING.md`. Xem bằng `/pendinglessons`, duyệt bằng `/approvelesson <id>` (nhóm CORE giới hạn tối đa 3 bài), bỏ qua bằng `/rejectlesson <id>`.
- Tài liệu mở rộng (`docs/`): khi game lớn, tách thiết kế từng hệ thống vào `docs/*.md` và khai báo 1 dòng trong `docs/index.md` (`- docs/combat.md | keys: combat, hp | ...`); Worker tự nạp tối đa 3 file khớp task (chỉ đọc). Dùng `/lint` trên Telegram để đối chiếu tài liệu với code thật.
- Asset 3 tầng (`asset_generator.py`): tự nhặt từ `/opt/game-factory/cc0-library/` (bạn có thể thả pack Kenney hoặc đồng bộ từ Cloudflare R2 bằng `/syncassets`) → tự gọi Polyfork REST API tải `.glb` on-demand + cache local → fallback Pillow/WAV.
- Xem trực quan & Chơi thử: sau mỗi task tự chụp ảnh scene qua `xvfb-run` (`GF_SCREENSHOT=1`) gửi Telegram và export bản Web HTML5 (`GF_WEB_EXPORT=1`, hoặc gõ `/web`).
- Backup chống sập VPS: gõ `/backup` trên Telegram để nhận file `.zip` chứa `backlog.json` + `LESSONS_LEARNED.md` (không gồm `.env`) và tự đẩy bản sao lên Cloudflare R2 (`backups/latest.zip`).
- Gate kiểm tra nạp toàn bộ `.gd/.tscn/.tres`, tự chạy unit test trong `tests/test_*.gd` (mọi hàm `test_*()`), và chạy thử 120 frame đầu — vẫn cần chơi thử trên máy thật.
- Oracle có thể thu hồi máy Always Free bị coi là nhàn rỗi. Giữ mã nguồn trên GitHub và sao lưu data/.
