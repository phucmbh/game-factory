"""Sinh/tải asset tạm cho các dòng [PLACEHOLDER] trong ASSETS.md
(CC0 local -> Polyfork .glb / Gemini .png -> Pillow/WAV).
Cú pháp:  - [PLACEHOLDER] res://assets/coin.png 32x32 #ffcc00
          - [PLACEHOLDER] res://assets/jump.wav 0.2s 440hz
          - [PLACEHOLDER] res://assets/windmill.glb windmill

Ảnh PNG do Gemini sinh chỉ kích hoạt khi có biến môi trường GEMINI_API_KEY;
nếu không, pipeline rơi đúng về hành vi cũ (ô màu đặc Pillow).
"""
import base64
import io
import math
import os
import re
import shutil
import struct
import wave
from pathlib import Path

import requests
from PIL import Image

LINE = re.compile(r"\[PLACEHOLDER\]\s+res://(assets/[\w./-]+\.(?:png|wav|glb))(.*)")
TOKEN_SPLIT = re.compile(r"[^a-z0-9]+")
SIZE_RE = re.compile(r"(\d+)x(\d+)")
COLOR_RE = re.compile(r"#[0-9a-fA-F]{6}\b")
POLYFORK_API = os.environ.get("POLYFORK_API_URL", "https://polyfork.dev/api/assets")
POLYFORK_CDN = os.environ.get("POLYFORK_CDN_URL", "https://polyfork.dev/cdn")
MAX_GLB_BYTES = 25 * 1024 * 1024

GEMINI_API_KEY = os.environ.get("GEMINI_API_KEY", "").strip()
GEMINI_IMAGE_MODEL = os.environ.get("GEMINI_IMAGE_MODEL", "gemini-2.5-flash-image").strip()
GEMINI_API_URL = f"https://generativelanguage.googleapis.com/v1beta/models/{GEMINI_IMAGE_MODEL}:generateContent"
GEMINI_MAX_CALLS_PER_RUN = int(os.environ.get("GF_GEMINI_MAX_CALLS", "20"))
GEMINI_MATTE = (255, 0, 255)  # phong nen mau-key trong prompt, tu go bang code (khong tin alpha model tra ve)
GEMINI_MATTE_TOLERANCE = 40
_gemini_calls_this_run = 0

GEMINI_STYLE_GUIDE = (
    "Premium chunky, friendly, high-end pre-rendered mobile game art, isometric southeast "
    "orthographic camera, warm upper-left sunlight, crisp silhouettes, soft ambient occlusion."
)
GEMINI_MIN_MATTE_RATIO = float(os.environ.get("GF_GEMINI_MIN_MATTE_RATIO", "0.05"))

# Lớp xoá nền thay thế bằng model phân đoạn cục bộ (rembg) thay cho color-key
# magenta, bật khi GF_GEMINI_BG_REMOVAL=rembg. Mặc định vẫn "matte" (hành vi cũ)
# vì rembg là nâng cấp CHẤT LƯỢNG khi cần, không phải yêu cầu bắt buộc.
GEMINI_BG_REMOVAL = os.environ.get("GF_GEMINI_BG_REMOVAL", "matte").strip().lower()
REMBG_MODEL = os.environ.get("GF_REMBG_MODEL", "u2netp").strip()
_rembg_session = None


def _tokens(text):
    return {t for t in TOKEN_SPLIT.split(text.lower()) if len(t) > 1}


def _find_cc0(rel, spec, cc0_dir):
    if not cc0_dir or not cc0_dir.is_dir():
        return None
    suffix = Path(rel).suffix.lower()
    stem = Path(rel).stem.lower()
    cleaned_spec = COLOR_RE.sub("", SIZE_RE.sub("", spec))
    wanted = _tokens(stem) | _tokens(cleaned_spec)
    best, best_score = None, 0
    for cand in cc0_dir.rglob(f"*{suffix}"):
        if not cand.is_file() or cand.is_symlink():
            continue
        c_stem = cand.stem.lower()
        score = 100 if c_stem == stem else 0
        score += 5 * len(wanted & _tokens(c_stem))
        parent_tokens = _tokens(cand.parent.relative_to(cc0_dir).as_posix())
        score += len(wanted & parent_tokens)
        if score > best_score:
            best, best_score = cand, score
    return best


def _fetch_polyfork_glb(rel, spec, out, cc0_dir):
    query = " ".join(re.sub(r"[^a-zA-Z0-9\s-]", " ", spec or Path(rel).stem).split())[:80]
    if not query:
        query = Path(rel).stem.replace("_", " ").replace("-", " ")
    headers = {}
    params = {"q": query}
    api_key = os.environ.get("POLYFORK_API_KEY", "").strip()
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"
    else:
        params["free"] = "1"
    try:
        r = requests.get(POLYFORK_API, params=params, headers=headers, timeout=20)
        r.raise_for_status()
        payload = r.json()
        items = payload if isinstance(payload, list) else (
            payload.get("assets") or payload.get("items") or payload.get("results") or []
        )
        if not items or not isinstance(items[0], dict):
            return False
        first = items[0]
        aid = first.get("id") or first.get("slug")
        glb_url = first.get("glb_url") or first.get("glb") or (f"{POLYFORK_CDN}/{aid}.glb" if aid else "")
        if not glb_url:
            return False
        dl = requests.get(glb_url, headers=headers, timeout=30)
        dl.raise_for_status()
        if not dl.content or len(dl.content) > MAX_GLB_BYTES:
            return False
        out.write_bytes(dl.content)
        if cc0_dir:
            try:
                cache_dir = cc0_dir / "polyfork"
                cache_dir.mkdir(parents=True, exist_ok=True)
                slug = re.sub(r"[^a-zA-Z0-9._-]", "_", Path(rel).stem)
                (cache_dir / f"{slug}.glb").write_bytes(dl.content)
            except OSError:
                pass
        return True
    except Exception as e:
        print(f"Polyfork tải lỗi ({rel}): {type(e).__name__}")
        return False


def _gemini_prompt(rel, spec, retry=False):
    subject = re.sub(r"[_\-]+", " ", Path(rel).stem).strip()
    cleaned_spec = COLOR_RE.sub("", SIZE_RE.sub("", spec or "")).strip()
    detail = f'"{subject}"' + (f", {cleaned_spec}" if cleaned_spec else "")
    prompt = (
        f"Asset type: single isolated game icon/prop sprite for a mobile game. Subject: {detail}.\n"
        f"Style: {GEMINI_STYLE_GUIDE}\n"
        "Composition: square canvas, subject centered, filling at most 70% of canvas width and height, "
        "at least 15% clear transparent-background margin on every edge, no cropping or cutoff parts.\n"
        "Background: one perfectly flat solid chroma magenta #FF00FF across the ENTIRE background and "
        "through every gap/hole inside the subject. No checkerboard, no gradient, no ground, no cast "
        "shadow outside the subject, no scenery. No text, no labels, no UI, no watermark, no grid lines, "
        "no border. The subject itself must never use magenta/pink pigment."
    )
    if retry:
        prompt += (
            "\nCORRECTION (previous attempt failed): you did not return a flat magenta background last "
            "time — it had a checkerboard, white, gray or scenery background instead. Replace it entirely "
            "with one perfectly flat solid pure magenta #FF00FF, extended through every internal gap of "
            "the subject. Do not tint the subject itself magenta."
        )
    return prompt


def _strip_gemini_matte(img):
    """Gỡ nền magenta phẳng mà prompt yêu cầu: alpha=0 cho vùng matte, khử viền
    ám magenta (despill) cho các pixel biên anti-alias còn lại. Trả về
    (ảnh RGBA, tỉ lệ pixel là matte) — tỉ lệ thấp bất thường nghĩa là model đã
    không theo prompt (vd trả checkerboard/scenery), dùng để quyết định có cần
    sinh lại lần 2 hay không."""
    img = img.convert("RGBA")
    mr, mg, mb = GEMINI_MATTE
    tol = GEMINI_MATTE_TOLERANCE
    out_px = []
    matte_pixels = 0
    for (r, g, b, a) in img.getdata():
        if abs(r - mr) <= tol and abs(g - mg) <= tol and abs(b - mb) <= tol:
            out_px.append((r, g, b, 0))
            matte_pixels += 1
            continue
        spill = min(r, b) - g  # viền còn dính sắc magenta (dư đỏ+lam so với lục)
        if spill > 0:
            r, b = max(0, r - spill), max(0, b - spill)
        out_px.append((r, g, b, a))
    img.putdata(out_px)
    matte_ratio = matte_pixels / max(1, img.width * img.height)
    return img, matte_ratio


def _remove_bg_rembg(img):
    """Xoá nền bằng model phân đoạn cục bộ (rembg) thay cho color-key magenta.
    Không phụ thuộc việc Gemini có trả đúng nền magenta hay không. Trả về None
    nếu rembg chưa cài hoặc lỗi — nơi gọi sẽ tự rơi về _strip_gemini_matte()."""
    global _rembg_session
    try:
        from rembg import new_session, remove
    except ImportError:
        print("Gemini: rembg chưa cài (pip install rembg[cpu]) — dùng lại magenta-matte.")
        return None
    try:
        if _rembg_session is None:
            _rembg_session = new_session(REMBG_MODEL)
        return remove(img.convert("RGB"), session=_rembg_session).convert("RGBA")
    except Exception as e:
        print(f"rembg lỗi ({type(e).__name__}) — dùng lại magenta-matte.")
        return None


def _fetch_gemini_png(rel, spec, out, w, h, cc0_dir):
    global _gemini_calls_this_run
    if not GEMINI_API_KEY:
        return False
    for attempt in range(2):  # gốc + tối đa 1 lần sửa matte, giống correction-prompt của web-coc
        if _gemini_calls_this_run >= GEMINI_MAX_CALLS_PER_RUN:
            print(f"Gemini bỏ qua ({rel}): đã đạt giới hạn {GEMINI_MAX_CALLS_PER_RUN} lần gọi/lượt chạy")
            return False
        _gemini_calls_this_run += 1
        try:
            body = {
                "contents": [{"parts": [{"text": _gemini_prompt(rel, spec, retry=(attempt == 1))}]}],
                "generationConfig": {"responseModalities": ["IMAGE"]},
            }
            r = requests.post(GEMINI_API_URL, params={"key": GEMINI_API_KEY}, json=body, timeout=60)
            r.raise_for_status()
            payload = r.json()
            parts = payload["candidates"][0]["content"]["parts"]
            inline = next((p["inlineData"] for p in parts if "inlineData" in p), None)
            if not inline or not inline.get("data"):
                print(f"Gemini không trả ảnh ({rel}, lần {attempt + 1})")
                continue
            raw = base64.b64decode(inline["data"])
            with Image.open(io.BytesIO(raw)) as src:
                img = _remove_bg_rembg(src) if GEMINI_BG_REMOVAL == "rembg" else None
                matte_ratio = 1.0  # rembg tự phân đoạn chủ thể, không cần đo tỉ lệ matte nữa
                if img is None:
                    img, matte_ratio = _strip_gemini_matte(src)
            if matte_ratio < GEMINI_MIN_MATTE_RATIO and attempt == 0:
                print(f"Gemini bỏ nền magenta ({rel}): chỉ {matte_ratio:.1%} nền là matte, thử sinh lại")
                continue
            img = img.resize((w, h), Image.Resampling.LANCZOS)
            img.save(out)
            if cc0_dir:
                try:
                    cache_dir = cc0_dir / "gemini"
                    cache_dir.mkdir(parents=True, exist_ok=True)
                    slug = re.sub(r"[^a-zA-Z0-9._-]", "_", Path(rel).stem)
                    shutil.copyfile(out, cache_dir / f"{slug}.png")
                except OSError:
                    pass
            return True
        except Exception as e:
            print(f"Gemini sinh ảnh lỗi ({rel}, lần {attempt + 1}): {type(e).__name__}")
            continue
    return False


def generate(repo):
    repo = Path(repo).resolve()
    manifest, made = repo / "ASSETS.md", []
    if not manifest.exists():
        return made
    cc0_env = os.environ.get("GF_CC0_DIR", "/opt/game-factory/cc0-library").strip()
    cc0_dir = Path(cc0_env) if cc0_env else None
    for rel, spec in LINE.findall(manifest.read_text(encoding="utf-8")):
        out = (repo / rel).resolve()
        if not out.is_relative_to(repo / "assets") or out.exists():
            continue
        out.parent.mkdir(parents=True, exist_ok=True)
        hit = _find_cc0(rel, spec, cc0_dir)
        if rel.endswith(".png"):
            size = SIZE_RE.search(spec)
            w, h = (min(int(v), 1024) or 1 for v in size.groups()) if size else (64, 64)
            if hit:
                with Image.open(hit) as img:
                    img = img.convert("RGBA")
                    if size:
                        img = img.resize((w, h), Image.Resampling.NEAREST)
                    img.save(out)
            elif _fetch_gemini_png(rel, spec, out, w, h, cc0_dir):
                pass
            else:
                color = COLOR_RE.search(spec)
                Image.new("RGBA", (w, h), color.group() if color else "#ff00ff").save(out)
            made.append(rel)
        elif rel.endswith(".wav"):
            if hit:
                shutil.copyfile(hit, out)
            else:
                sec = re.search(r"([\d.]+)s\b", spec)
                hz = re.search(r"(\d+)\s*hz", spec, re.I)
                dur = min(float(sec.group(1)) if sec else 0.2, 3.0)
                freq, rate = int(hz.group(1)) if hz else 440, 22050
                n = int(dur * rate)
                with wave.open(str(out), "wb") as f:
                    f.setnchannels(1)
                    f.setsampwidth(2)
                    f.setframerate(rate)
                    f.writeframes(b"".join(struct.pack("<h", int(8000 * (1 - i / n) * math.sin(2 * math.pi * freq * i / rate))) for i in range(n)))
            made.append(rel)
        elif rel.endswith(".glb"):
            if hit:
                shutil.copyfile(hit, out)
                made.append(rel)
            elif _fetch_polyfork_glb(rel, spec, out, cc0_dir):
                made.append(rel)
    return made
