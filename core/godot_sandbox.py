"""Chạy Godot 4.8 trong sandbox user `gamerun`: Quality Gate + Unit Test, Chụp ảnh màn hình, Export Web HTML5."""
import os
import re
import shutil
import subprocess
import tempfile
from pathlib import Path

from core.config import (
    ANSI,
    BAD_LOG,
    ENABLE_SCREENSHOT,
    REPO,
    SANDBOX_ROOT,
    SANDBOX_USER,
    WEB_DIR,
    WEB_URL,
)
from core.infra import read

GATE_GD = '''extends Node

func _ready() -> void:
\t_walk("res://")
\t_run_tests()
\tprint("GATE_DONE")
\tget_tree().quit()

func _walk(dir: String) -> void:
\tfor d in DirAccess.get_directories_at(dir):
\t\tif not d.begins_with("."):
\t\t\t_walk(dir.path_join(d))
\tfor f in DirAccess.get_files_at(dir):
\t\tif f.get_extension() in ["gd", "tscn", "tres"] and not f.begins_with("__gate__"):
\t\t\tvar res := load(dir.path_join(f))
\t\t\tif res == null:
\t\t\t\tprint("GATE_FAIL load ", dir.path_join(f))
\t\t\telif res is PackedScene:
\t\t\t\tvar node: Node = res.instantiate()
\t\t\t\tif node == null:
\t\t\t\t\tprint("GATE_FAIL instantiate ", dir.path_join(f))
\t\t\t\telse:
\t\t\t\t\tnode.free()

func _run_tests() -> void:
\tif not DirAccess.dir_exists_absolute("res://tests"):
\t\treturn
\tvar files: PackedStringArray = DirAccess.get_files_at("res://tests")
\tfiles.sort()
\tfor f in files:
\t\tif f.begins_with("test_") and f.ends_with(".gd"):
\t\t\tvar path := "res://tests/" + f
\t\t\tvar scr = load(path)
\t\t\tif scr == null:
\t\t\t\tprint("GATE_FAIL test load ", path)
\t\t\t\tcontinue
\t\t\tvar obj = scr.new()
\t\t\tif obj == null:
\t\t\t\tprint("GATE_FAIL test new ", path)
\t\t\t\tcontinue
\t\t\tfor m in obj.get_method_list():
\t\t\t\tvar mname: String = m["name"]
\t\t\t\tif mname.begins_with("test_"):
\t\t\t\t\tvar res = obj.call(mname)
\t\t\t\t\tif res is bool and not res:
\t\t\t\t\t\tprint("GATE_FAIL ", path, "::", mname)
\t\t\t\t\telif res is String and res != "":
\t\t\t\t\t\tprint("GATE_FAIL ", path, "::", mname, " ", res)
\t\t\tif obj is Node:
\t\t\t\tobj.free()
'''

GATE_TSCN = '''[gd_scene format=3]

[ext_resource type="Script" path="res://__gate__.gd" id="1"]

[node name="Gate" type="Node"]
script = ExtResource("1")
'''

SHOT_GD = '''extends Node

var _frames := 0

func _ready() -> void:
\tvar main_path: String = ProjectSettings.get_setting("application/run/main_scene", "")
\tif main_path != "":
\t\tvar packed = load(main_path)
\t\tif packed is PackedScene:
\t\t\tvar inst: Node = packed.instantiate()
\t\t\tif inst != null:
\t\t\t\tadd_child(inst)

func _process(_delta: float) -> void:
\t_frames += 1
\tif _frames >= 15:
\t\tvar img := get_viewport().get_texture().get_image()
\t\tif img != null:
\t\t\timg.save_png("res://__shot__.png")
\t\tget_tree().quit()
'''

SHOT_TSCN = '''[gd_scene format=3]

[ext_resource type="Script" path="res://__shot__.gd" id="1"]

[node name="Shot" type="Node"]
script = ExtResource("1")
'''

EXPORT_PRESETS_WEB = '''[preset.0]

name="Web"
platform="Web"
runnable=true
dedicated_server=false
custom_features=""
export_filter="all_resources"
include_filter=""
exclude_filter=""
export_path=""
'''

# {i} = chi so preset (de ghep noi tiep neu export_presets.cfg da co preset khac);
# {slug}/{display} = ten goi/ten hien thi lay tu project.godot. Da test thuc te tren
# ARM64 (Oracle VPS) -- can qemu-user-static + goi amd64 (libc6, libstdc++6, zlib1g)
# de aapt2/zipalign (binary x86-64) chay duoc, va build-tools/platform dung ban Godot
# 4.8 doi hoi (build-tools;36.1.0, platforms;android-36) du gradle_build=false.
EXPORT_PRESET_ANDROID_TEMPLATE = '''[preset.{i}]

name="Android"
platform="Android"
runnable=true
advanced_options=false
dedicated_server=false
custom_features=""
export_filter="all_resources"
include_filter=""
exclude_filter=""
export_path=""
encryption_include_filters=""
encryption_exclude_filters=""
encrypt_pck=false
encrypt_directory=false

[preset.{i}.options]

custom_template/debug=""
custom_template/release=""
gradle_build/use_gradle_build=false
gradle_build/export_format=0
architectures/armeabi-v7a=false
architectures/arm64-v8a=true
architectures/x86=false
architectures/x86_64=false
version/code=1
version/name="1.0"
package/unique_name="com.gamefactory.{slug}"
package/name="{display}"
package/signed=true
package/app_category=2
package/retain_data_on_uninstall=false
package/exclude_from_recents=false
package/show_as_launcher_app=false
screen/immersive_mode=true
screen/support_small=true
screen/support_normal=true
screen/support_large=true
screen/support_xlarge=true
user_data_backup/allow=false
command_line/extra_args=""
apk_expansion/enable=false
permissions/custom_permissions=PackedStringArray()
'''


def _next_preset_index(content):
    indices = [int(m) for m in re.findall(r"^\[preset\.(\d+)\]$", content, re.M)]
    return (max(indices) + 1) if indices else 0


def _ensure_preset(project, platform_name, build_block):
    """Dam bao export_presets.cfg co it nhat 1 preset cho `platform_name`; neu chua co
    thi THEM VAO cuoi file (khong dong den preset da co san) -- de export_web() va
    export_android() cung chay duoc tren 1 project ma khong ghi de nhau."""
    presets = project / "export_presets.cfg"
    content = presets.read_text(encoding="utf-8") if presets.is_file() else ""
    if f'platform="{platform_name}"' in content:
        return
    index = _next_preset_index(content)
    block = build_block(index)
    old = os.umask(0o007)
    try:
        with presets.open("a", encoding="utf-8") as f:
            if content and not content.endswith("\n\n"):
                f.write("\n" if content.endswith("\n") else "\n\n")
            f.write(block)
        os.chmod(presets, 0o660)
    finally:
        os.umask(old)


def _project_display_name(project):
    godot_cfg = project / "project.godot"
    text = godot_cfg.read_text(encoding="utf-8") if godot_cfg.is_file() else ""
    m = re.search(r'config/name\s*=\s*"([^"]*)"', text)
    return m.group(1) if m and m.group(1) else "Game"


def _package_slug(display_name):
    return re.sub(r"[^a-z0-9]+", "", display_name.lower()) or "game"


def godot(project, *args):
    cmd = [
        "/usr/bin/timeout", "-k", "5", "180", "/usr/local/bin/godot",
        "--headless", "--path", str(project), *args,
    ]
    if SANDBOX_USER:
        cmd = ["sudo", "-n", "-H", "-u", SANDBOX_USER, *cmd]
    p = subprocess.run(
        cmd, cwd=project, capture_output=True, text=True, errors="replace",
        env={"PATH": "/usr/bin:/bin", "HOME": os.environ.get("HOME", "/tmp")},
    )
    return p.returncode, p.stdout + p.stderr


def _prepare_sandbox_project(box):
    box.chmod(0o2770)
    project = box / "game"
    old = os.umask(0o007)
    try:
        shutil.copytree(
            REPO, project, symlinks=False,
            ignore=shutil.ignore_patterns(".git", ".godot"),
            copy_function=shutil.copyfile,
        )
        for root, _, files in os.walk(project):
            os.chmod(root, 0o2770)
            for fn in files:
                os.chmod(Path(root) / fn, 0o660)
    finally:
        os.umask(old)
    return project


def quality_gate():
    box = Path(tempfile.mkdtemp(dir=SANDBOX_ROOT))
    try:
        project = _prepare_sandbox_project(box)
        old = os.umask(0o007)
        try:
            (project / "__gate__.gd").write_text(GATE_GD, encoding="utf-8")
            (project / "__gate__.tscn").write_text(GATE_TSCN, encoding="utf-8")
        finally:
            os.umask(old)
        steps = [
            ("import", ["--import"]),
            ("load", ["res://__gate__.tscn", "--quit-after", "600"]),
        ]
        if "run/main_scene" in read("project.godot"):
            steps.append(("run", ["--quit-after", "120"]))
        for name, args in steps:
            code, log = godot(project, *args)
            log = "\n".join(
                l for l in ANSI.sub("", log).splitlines()
                if l.strip() and not l.startswith(("[ ", "[  ", "[1", "[9", "[ DONE"))
            )
            bad = code != 0 or BAD_LOG.search(log) or (name == "load" and "GATE_DONE" not in log)
            if bad:
                return False, f"[bước {name}, exit {code}]\n{log[-4000:]}"
        return True, ""
    finally:
        shutil.rmtree(box, ignore_errors=True)


def capture_screenshot():
    """Chụp ảnh scene qua xvfb-run + OpenGL3 software trong sandbox gamerun (lỗi không block task)."""
    if not ENABLE_SCREENSHOT or not shutil.which("xvfb-run") or "run/main_scene" not in read("project.godot"):
        return None
    box = Path(tempfile.mkdtemp(dir=SANDBOX_ROOT))
    try:
        project = _prepare_sandbox_project(box)
        old = os.umask(0o007)
        try:
            (project / "__shot__.gd").write_text(SHOT_GD, encoding="utf-8")
            (project / "__shot__.tscn").write_text(SHOT_TSCN, encoding="utf-8")
        finally:
            os.umask(old)
        godot(project, "--import")
        cmd = [
            "/usr/bin/timeout", "-k", "5", "60",
            "/usr/bin/xvfb-run", "-a",
            "/usr/local/bin/godot", "--rendering-driver", "opengl3",
            "--path", str(project), "res://__shot__.tscn", "--quit-after", "300",
        ]
        if SANDBOX_USER:
            cmd = ["sudo", "-n", "-H", "-u", SANDBOX_USER, *cmd]
        subprocess.run(
            cmd, cwd=project, capture_output=True, text=True, errors="replace",
            env={"PATH": "/usr/bin:/bin", "HOME": os.environ.get("HOME", "/tmp")},
        )
        shot = project / "__shot__.png"
        if shot.is_file() and shot.stat().st_size > 0:
            return shot.read_bytes()
        return None
    except Exception as e:
        print("Chụp ảnh lỗi (bỏ qua):", type(e).__name__, e)
        return None
    finally:
        shutil.rmtree(box, ignore_errors=True)


def export_web(tag=""):
    """Export bản Web (HTML5) trong sandbox gamerun và cập nhật thư mục web-preview."""
    if not (REPO / "project.godot").is_file():
        return False, "Chưa có project.godot trong workspace."
    box = Path(tempfile.mkdtemp(dir=SANDBOX_ROOT))
    try:
        project = _prepare_sandbox_project(box)
        out_dir = box / "web_out"
        old = os.umask(0o007)
        try:
            out_dir.mkdir(parents=True, exist_ok=True)
            out_dir.chmod(0o2770)
            presets = project / "export_presets.cfg"
            if not presets.is_file():
                presets.write_text(EXPORT_PRESETS_WEB, encoding="utf-8")
                os.chmod(presets, 0o660)
        finally:
            os.umask(old)
        godot(project, "--import")
        code, log = godot(project, "--export-release", "Web", str(out_dir / "index.html"))
        if code != 0 or not (out_dir / "index.html").is_file():
            return False, f"Export Web lỗi (exit {code}): {log[-600:]}"
        WEB_DIR.parent.mkdir(parents=True, exist_ok=True)
        staging = WEB_DIR.parent / f"{WEB_DIR.name}.tmp"
        if staging.exists():
            shutil.rmtree(staging, ignore_errors=True)
        shutil.copytree(out_dir, staging, copy_function=shutil.copyfile)
        if WEB_DIR.exists():
            shutil.rmtree(WEB_DIR, ignore_errors=True)
        staging.replace(WEB_DIR)
        if WEB_URL:
            sep = "&" if "?" in WEB_URL else "?"
            url = f"{WEB_URL}{sep}v={tag}" if tag else WEB_URL
            return True, url
        return True, str(WEB_DIR)
    except Exception as e:
        return False, f"Export Web lỗi: {type(e).__name__}: {e}"
    finally:
        shutil.rmtree(box, ignore_errors=True)


ANDROID_APK_NAME = "android-debug.apk"


def export_android(tag=""):
    """Export bản Android (APK debug, tự ký) trong sandbox gamerun và đặt vào cùng
    thư mục web-preview (để tải trực tiếp qua link, giống cách export_web() làm).
    Lưu ý: export_web() thay THẾ TOÀN BỘ WEB_DIR mỗi lần chạy -- nên trong run()/
    test_and_preview() luôn gọi export_web() TRƯỚC rồi mới gọi export_android(),
    nếu không APK sẽ bị xoá theo khi Web export chạy sau."""
    if not (REPO / "project.godot").is_file():
        return False, "Chưa có project.godot trong workspace."
    box = Path(tempfile.mkdtemp(dir=SANDBOX_ROOT))
    try:
        project = _prepare_sandbox_project(box)
        display_name = _project_display_name(project)
        slug = _package_slug(display_name)
        _ensure_preset(
            project, "Android",
            lambda i: EXPORT_PRESET_ANDROID_TEMPLATE.format(i=i, slug=slug, display=display_name),
        )
        out_dir = box / "android_out"
        old = os.umask(0o007)
        try:
            out_dir.mkdir(parents=True, exist_ok=True)
            out_dir.chmod(0o2770)
        finally:
            os.umask(old)
        godot(project, "--import")
        apk_path = out_dir / ANDROID_APK_NAME
        code, log = godot(project, "--export-debug", "Android", str(apk_path))
        if code != 0 or not apk_path.is_file():
            return False, f"Export Android lỗi (exit {code}): {log[-800:]}"
        WEB_DIR.mkdir(parents=True, exist_ok=True)
        dest = WEB_DIR / ANDROID_APK_NAME
        staging = WEB_DIR / f"{ANDROID_APK_NAME}.tmp"
        shutil.copyfile(apk_path, staging)
        staging.replace(dest)
        if WEB_URL:
            base = WEB_URL.split("?", 1)[0]
            if not base.endswith("/"):
                base += "/"
            url = f"{base}{ANDROID_APK_NAME}"
            return True, url
        return True, str(dest)
    except Exception as e:
        return False, f"Export Android lỗi: {type(e).__name__}: {e}"
    finally:
        shutil.rmtree(box, ignore_errors=True)
