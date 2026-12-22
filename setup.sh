#!/usr/bin/env bash
# Cài xưởng game trên Ubuntu (ARM64 hoặc x86_64). Chạy: sudo bash setup.sh
# SKIP_SERVICES=1 để bỏ qua Magpie, systemd, cron, tường lửa (dùng khi thử trong container).
set -euo pipefail
[[ $EUID -eq 0 ]] || { echo "Hãy chạy bằng sudo"; exit 1; }
SRC="$(cd "$(dirname "$0")" && pwd)"
APP=/opt/game-factory
GODOT_VER=4.8-stable
case "$(uname -m)" in
  aarch64) ARCH=arm64 ;;
  x86_64)  ARCH=x86_64 ;;
  *) echo "Kiến trúc CPU không hỗ trợ"; exit 1 ;;
esac

apt-get update -qq
DEBIAN_FRONTEND=noninteractive apt-get install -y -qq git curl unzip jq python3 python3-venv libfontconfig1 sudo cron iptables xvfb libgl1-mesa-dri >/dev/null

# factory: chạy bot, giữ token. gamerun: chỉ chạy code game do AI viết.
id factory &>/dev/null || useradd -m -s /bin/bash factory
id gamerun &>/dev/null || useradd -r -m -d /var/lib/gamerun -s /usr/sbin/nologin gamerun
usermod -aG gamerun factory
chmod 700 /home/factory

if [[ ! -x /usr/local/bin/godot ]]; then
  TMP=$(mktemp -d)
  F="Godot_v${GODOT_VER}_linux.${ARCH}"
  curl -fsSL -o "$TMP/godot.zip" "https://github.com/godotengine/godot-builds/releases/download/${GODOT_VER}/${F}.zip"
  unzip -q "$TMP/godot.zip" -d "$TMP"
  install -m 755 "$TMP/$F" /usr/local/bin/godot
  rm -rf "$TMP"
fi

if [[ "${SKIP_TEMPLATES:-0}" != 1 ]]; then
  TPL_DIR="/var/lib/gamerun/.local/share/godot/export_templates/${GODOT_VER/-/.}"
  if [[ ! -d "$TPL_DIR" ]]; then
    TMP=$(mktemp -d)
    curl -fsSL -o "$TMP/templates.tpz" "https://github.com/godotengine/godot-builds/releases/download/${GODOT_VER}/Godot_v${GODOT_VER}_export_templates.tpz"
    unzip -q "$TMP/templates.tpz" -d "$TMP"
    mkdir -p "$TPL_DIR"
    cp -r "$TMP/templates/." "$TPL_DIR/"
    chown -R gamerun:gamerun /var/lib/gamerun/.local
    rm -rf "$TMP"
  fi
fi

install -d -o factory -g factory -m 750 $APP $APP/core $APP/data $APP/data/web-preview $APP/cc0-library
install -d -o factory -g gamerun -m 2770 /var/lib/gf-sandbox
for f in orchestrator.py telegram_bot.py web_preview.py; do
  install -o factory -g factory -m 640 "$SRC/$f" "$APP/$f"
done
for f in "$SRC"/core/*.py; do
  install -o factory -g factory -m 640 "$f" "$APP/core/$(basename "$f")"
done
[[ -f $APP/LESSONS_LEARNED.md ]] || install -o factory -g factory -m 640 "$SRC/LESSONS_LEARNED.md" $APP/
if [[ ! -f $APP/.env ]]; then
  if [[ -f "$SRC/.env" ]]; then
    install -o factory -g factory -m 600 "$SRC/.env" $APP/.env
  else
    install -o factory -g factory -m 600 /dev/null $APP/.env
    cat > $APP/.env <<'ENV'
TELEGRAM_BOT_TOKEN=
TELEGRAM_CHAT_ID=
MAGPIE_GATEWAY_KEY=magpie
GF_WORKER_MODE=aider
GF_REVIEW=1
GF_SCREENSHOT=1
GF_WEB_EXPORT=1
GF_WEB_URL=
GF_CC0_DIR=/opt/game-factory/cc0-library
POLYFORK_API_KEY=
R2_ENDPOINT=
R2_BUCKET=
R2_ACCESS_KEY_ID=
R2_SECRET_ACCESS_KEY=
GF_GAME_REPO=
ENV
  fi
fi
if [[ -f "$SRC/deploy_key" ]]; then
  install -d -o factory -g factory -m 700 /home/factory/.ssh
  install -o factory -g factory -m 600 "$SRC/deploy_key" /home/factory/.ssh/id_ed25519
  ssh-keyscan -t ed25519 github.com >> /home/factory/.ssh/known_hosts 2>/dev/null || true
  chown factory:factory /home/factory/.ssh/known_hosts
  chmod 644 /home/factory/.ssh/known_hosts
  sudo -u factory -H git config --global user.name "game-bot"
  sudo -u factory -H git config --global user.email "bot@example.com"
fi
[[ -d $APP/venv ]] || sudo -u factory python3 -m venv $APP/venv
sudo -u factory -H $APP/venv/bin/pip install -q --upgrade pip
sudo -u factory -H $APP/venv/bin/pip install -q requests python-dotenv python-telegram-bot pillow aider-chat boto3 google-play-scraper

cat > /etc/sudoers.d/game-factory <<'EOS'
Defaults>gamerun umask=0007, umask_override
factory ALL=(gamerun) NOPASSWD: /usr/bin/timeout -k 5 180 /usr/local/bin/godot *
factory ALL=(gamerun) NOPASSWD: /usr/bin/timeout -k 5 60 /usr/bin/xvfb-run -a /usr/local/bin/godot *
EOS
chmod 440 /etc/sudoers.d/game-factory
visudo -cf /etc/sudoers.d/game-factory >/dev/null

if [[ "${SKIP_SERVICES:-0}" == 1 ]]; then echo "Xong (bỏ qua service)."; exit 0; fi

# Chặn toàn bộ mạng của user gamerun (kể cả gateway Magpie trên localhost)
cat > /etc/systemd/system/gf-firewall.service <<'EOS'
[Unit]
Description=Block network for game sandbox user
After=network-pre.target
[Service]
Type=oneshot
RemainAfterExit=yes
ExecStart=/bin/sh -c 'for t in iptables ip6tables; do $t -C OUTPUT -m owner --uid-owner gamerun -j REJECT 2>/dev/null || $t -I OUTPUT -m owner --uid-owner gamerun -j REJECT; done'
[Install]
WantedBy=multi-user.target
EOS

sudo -u factory -H sh -c 'curl -fsSL https://usemagpie.ai/install.sh | MAGPIE_CLI=1 sh'
cat > /etc/systemd/system/magpie-gateway.service <<'EOS'
[Unit]
Description=Magpie gateway
After=network-online.target
[Service]
User=factory
EnvironmentFile=-/opt/game-factory/.env
ExecStart=/home/factory/.local/bin/magpie serve
Restart=always
RestartSec=10
[Install]
WantedBy=multi-user.target
EOS

cat > /etc/systemd/system/gf-bot.service <<EOS
[Unit]
Description=Game factory Telegram bot
After=network-online.target
[Service]
User=factory
WorkingDirectory=$APP
ExecStart=$APP/venv/bin/python telegram_bot.py
Restart=always
RestartSec=15
[Install]
WantedBy=multi-user.target
EOS

cat > /etc/systemd/system/gf-web.service <<EOS
[Unit]
Description=Game factory HTML5 web preview server
After=network-online.target
[Service]
User=factory
WorkingDirectory=$APP
EnvironmentFile=-$APP/.env
ExecStart=$APP/venv/bin/python web_preview.py
Restart=always
RestartSec=10
[Install]
WantedBy=multi-user.target
EOS

# Cron để sẵn ở dạng chú thích: chỉ bật sau khi chạy tay ổn
[[ -f /etc/cron.d/game-factory ]] || cat > /etc/cron.d/game-factory <<EOS
# Bỏ dấu # ở 2 dòng dưới để bật chạy tự động mỗi 2 giờ và backup R2 hằng ngày lúc 00:15
#0 */2 * * * factory cd $APP && flock -n $APP/data/run.lock venv/bin/python orchestrator.py run >> $APP/data/cron.log 2>&1
#15 0 * * * factory cd $APP && venv/bin/python orchestrator.py backup >> $APP/data/cron.log 2>&1
EOS

systemctl daemon-reload
systemctl enable --now gf-firewall.service magpie-gateway.service gf-web.service
systemctl enable gf-bot.service

# Khôi phục tự động nếu có sẵn .env (R2 + GF_GAME_REPO + Telegram)
if grep -qE '^R2_BUCKET=.+' $APP/.env && [[ ! -f $APP/data/backlog.json ]]; then
  sudo -u factory -H sh -c "cd $APP && venv/bin/python orchestrator.py restore" || true
fi
GAME_REPO=$(grep -E '^GF_GAME_REPO=' $APP/.env | head -n1 | cut -d= -f2- || true)
if [[ -n "$GAME_REPO" && ! -d $APP/workspace/.git ]]; then
  sudo -u factory -H sh -c "cd $APP && venv/bin/python orchestrator.py init '$GAME_REPO'" || true
fi
if grep -qE '^TELEGRAM_BOT_TOKEN=.+' $APP/.env && grep -qE '^TELEGRAM_CHAT_ID=.+' $APP/.env; then
  systemctl start gf-bot.service || true
fi
echo "Xong. Làm tiếp các bước trong README.md"
