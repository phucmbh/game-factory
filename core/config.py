"""Cấu hình chung, đường dẫn và bộ khung template dự án Godot 4.8."""
import os
import re
from pathlib import Path

from dotenv import load_dotenv

APP = Path(os.environ.get("GF_APP", Path(__file__).resolve().parent.parent))
load_dotenv(APP / ".env")

REPO = APP / "workspace"
DATA = APP / "data"
BACKLOG = DATA / "backlog.json"
GDD_PENDING = DATA / "gdd_pending.json"
IMPROVE_PENDING = DATA / "improve_pending.json"
PLAYSTORE_REPORT = DATA / "playstore_report.json"
LAST_TESTED_COMMIT = DATA / "last_tested_commit.txt"
AUTOPILOT_FLAG = DATA / "autopilot.on"
LESSONS_LEARNED = APP / "LESSONS_LEARNED.md"
LESSONS_PENDING = DATA / "LESSONS_PENDING.md"
LESSONS_LOCK = DATA / "lessons.lock"
CC0_DIR = Path(os.environ.get("GF_CC0_DIR", str(APP / "cc0-library")))
WEB_DIR = Path(os.environ.get("GF_WEB_DIR", str(DATA / "web-preview")))

WEB_URL = os.environ.get("GF_WEB_URL", "").strip()
if WEB_URL and not WEB_URL.endswith("/") and not WEB_URL.endswith(".html"):
    WEB_URL += "/"

ENABLE_SCREENSHOT = os.environ.get("GF_SCREENSHOT", "1").strip().lower() in ("1", "true", "yes")
ENABLE_WEB_EXPORT = os.environ.get("GF_WEB_EXPORT", "1").strip().lower() in ("1", "true", "yes")
ENABLE_ANDROID_EXPORT = os.environ.get("GF_ANDROID_EXPORT", "1").strip().lower() in ("1", "true", "yes")
ENABLE_REVIEW = os.environ.get("GF_REVIEW", "1").strip().lower() in ("1", "true", "yes")

BRANCH = "auto-dev"
SANDBOX_ROOT = os.environ.get("GF_SANDBOX_ROOT", "/var/lib/gf-sandbox")
SANDBOX_USER = os.environ.get("GF_SANDBOX_USER", "gamerun")
GATEWAY = os.environ.get("MAGPIE_URL", "http://127.0.0.1:3425/v1")
WORKER_MODE = os.environ.get("GF_WORKER_MODE", "aider").strip().lower()
AIDER_BIN = os.environ.get("GF_AIDER_BIN", str(APP / "venv/bin/aider"))

ALLOWED = {
    "scripts": {".gd"},
    "scenes": {".tscn", ".tres"},
    "assets": {".tres", ".json"},
    "tests": {".gd"},
}

ANSI = re.compile(r"\x1b\[[0-9;]*m")
BAD_LOG = re.compile(r"SCRIPT ERROR|Parse Error|^ERROR:|Failed to load|GATE_FAIL", re.M)
DOC_INDEX_LINE = re.compile(r"^-\s+(docs/[\w./-]+\.md)\s*\|\s*keys:\s*([^|]+)(?:\|.*)?$", re.I)

TEMPLATE = {
    "project.godot": 'config_version=5\n\n[application]\nconfig/name="Game"\nrun/main_scene="res://scenes/main.tscn"\n',
    "scenes/main.tscn": '[gd_scene format=3]\n\n[node name="Main" type="Node2D"]\n',
    "GDD.md": "# GDD\nViết luật chơi, core loop, điều khiển, 3-5 tính năng MVP.\n",
    "RULES.md": (
        "# RULES — Chuẩn dự án Godot 4.8\n\n"
        "## 1. Cấu trúc thư mục bắt buộc\n"
        "- `scenes/main.tscn`: cảnh gốc (Main).\n"
        "- `scenes/ui/`: HUD, menu, popup, màn hình kết thúc.\n"
        "- `scenes/entities/`: nhân vật, kẻ địch, vật phẩm, đạn.\n"
        "- `scenes/levels/`: các màn chơi / bản đồ.\n"
        "- `scripts/main.gd`, `scripts/ui/`, `scripts/entities/`: mỗi scene `.tscn` đi kèm đúng 1 script `.gd` cùng tên.\n"
        "- `scripts/components/`: component tái sử dụng (HealthComponent, Hitbox, Hurtbox...).\n"
        "- `scripts/systems/`: logic dùng chung (điểm, lưu/tải, âm thanh, quản lý sóng).\n"
        "- `scripts/resources/`: dữ liệu thuần kế thừa `Resource` (`class_name`).\n"
        "- `assets/sprites/`, `assets/audio/`, `assets/models/`: tài nguyên game (khai báo placeholder trong `ASSETS.md`).\n"
        "- `tests/test_<ten>.gd`: unit test (`extends RefCounted`, hàm `test_*()` trả về `true`/`\"\"` khi đạt).\n\n"
        "## 2. Chống rác & Đặt tên\n"
        "- Toàn bộ file và thư mục dùng `snake_case` tiếng Anh không dấu; tên Node và `class_name` dùng `PascalCase`.\n"
        "- Ưu tiên sửa/mở rộng file đã có; chỉ tạo file mới khi là scene, component hoặc system độc lập rõ ràng.\n"
        "- Cấm tạo file trùng chức năng hoặc hậu tố tạm (`_v2`, `_new`, `_old`, `_backup`, `temp_`).\n\n"
        "## 3. Nguyên tắc code Godot 4\n"
        "- Khai báo kiểu tĩnh rõ ràng cho biến, tham số và giá trị trả về (`var hp: int = 100`, `func hit(dmg: int) -> void:`).\n"
        "- Composition over Inheritance: tách hành vi vào component nhỏ thay vì kế thừa nhiều tầng.\n"
        "- Signal Up, Call Down: cha gọi hàm xuống con; con bắn `signal` lên cha. Cấm dùng đường dẫn ngược `get_node(\"../../...\")`.\n"
        "- Dùng `@onready`, Scene Unique Names (`%NodeName`) hoặc `get_node_or_null()`; kiểm tra `is_instance_valid()` với node động.\n"
        "- Dùng API Godot 4 (`await`, `instantiate()`, `@export`, `TileMapLayer`, `signal.connect(Callable)`), không dùng cú pháp Godot 3.\n"
    ),
    "ASSETS.md": "# ASSETS\n",
    "docs/index.md": "# DOCS INDEX\n<!-- Mỗi dòng: - docs/<ten>.md | keys: tu_khoa_1, tu_khoa_2 | Tóm tắt 1 dòng -->\n",
    ".gitignore": ".godot/\n.aider*\n",
}
