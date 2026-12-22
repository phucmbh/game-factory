"""Sinh/tải asset tạm cho các dòng [PLACEHOLDER] trong ASSETS.md (3 tầng: CC0 local -> Polyfork .glb -> Pillow/WAV).
Cú pháp:  - [PLACEHOLDER] res://assets/coin.png 32x32 #ffcc00
          - [PLACEHOLDER] res://assets/jump.wav 0.2s 440hz
          - [PLACEHOLDER] res://assets/windmill.glb windmill
"""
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
