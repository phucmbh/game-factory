"""Đồng bộ kho asset CC0 và backup trạng thái xưởng với Cloudflare R2 (S3-compatible)."""
import datetime
import os
import tempfile
import zipfile
from pathlib import Path

BACKUP_ITEMS = (
    ("LESSONS_LEARNED.md", False),
    ("data/backlog.json", True),
    ("data/LESSONS_PENDING.md", True),
    ("data/error_counts.json", True),
)


def is_configured():
    return all(os.environ.get(k, "").strip() for k in (
        "R2_ENDPOINT", "R2_BUCKET", "R2_ACCESS_KEY_ID", "R2_SECRET_ACCESS_KEY"
    ))


def _client():
    import boto3

    return boto3.client(
        "s3",
        endpoint_url=os.environ["R2_ENDPOINT"].strip(),
        aws_access_key_id=os.environ["R2_ACCESS_KEY_ID"].strip(),
        aws_secret_access_key=os.environ["R2_SECRET_ACCESS_KEY"].strip(),
        region_name="auto",
    )


def _bucket():
    return os.environ["R2_BUCKET"].strip()


def make_backup_zip(app_dir, data_dir, out_zip=None):
    """Nén backlog và trí nhớ bài học thành file .zip (không bao giờ kèm .env hay key)."""
    app_dir, data_dir = Path(app_dir), Path(data_dir)
    if out_zip is None:
        ts = datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%d-%H%M%S")
        out_zip = Path(tempfile.gettempdir()) / f"gf-backup-{ts}.zip"
    else:
        out_zip = Path(out_zip)
    count = 0
    with zipfile.ZipFile(out_zip, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for rel, in_data in BACKUP_ITEMS:
            src = (data_dir / Path(rel).name) if in_data else (app_dir / rel)
            if src.is_file():
                zf.write(src, arcname=rel)
                count += 1
    return out_zip, count


def upload_backup(zip_path):
    if not is_configured():
        return None
    zip_path = Path(zip_path)
    s3, bucket = _client(), _bucket()
    ts = datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%d-%H%M%S")
    dated_key = f"backups/factory-{ts}.zip"
    s3.upload_file(str(zip_path), bucket, dated_key)
    s3.upload_file(str(zip_path), bucket, "backups/latest.zip")
    return dated_key


def restore_backup(app_dir, data_dir):
    """Kéo backups/latest.zip từ R2 và khôi phục an toàn các file trạng thái."""
    if not is_configured():
        return False, "Chưa cấu hình R2 trong .env."
    app_dir, data_dir = Path(app_dir), Path(data_dir)
    data_dir.mkdir(parents=True, exist_ok=True)
    allowed = {rel: (data_dir / Path(rel).name if in_data else app_dir / rel) for rel, in_data in BACKUP_ITEMS}
    s3, bucket = _client(), _bucket()
    with tempfile.NamedTemporaryFile(suffix=".zip", delete=False) as tf:
        tmp_zip = Path(tf.name)
    try:
        s3.download_file(bucket, "backups/latest.zip", str(tmp_zip))
        restored = []
        with zipfile.ZipFile(tmp_zip, "r") as zf:
            for name in zf.namelist():
                if name in allowed:
                    dest = allowed[name]
                    dest.parent.mkdir(parents=True, exist_ok=True)
                    tmp_dest = dest.with_suffix(dest.suffix + ".tmp")
                    tmp_dest.write_bytes(zf.read(name))
                    tmp_dest.replace(dest)
                    restored.append(name)
        return True, f"Đã khôi phục từ R2: {', '.join(restored) or 'không có file nào'}"
    except Exception as e:
        return False, f"Không khôi phục được từ R2 ({type(e).__name__}: {str(e)[:200]})"
    finally:
        tmp_zip.unlink(missing_ok=True)


def sync_assets(local_dir, prefix="cc0-library/"):
    """Đồng bộ 2 chiều kho asset: tải file thiếu về VPS và đẩy file mới (như cache Polyfork) lên R2."""
    if not is_configured():
        return 0, 0, "Chưa cấu hình R2 trong .env."
    local_dir = Path(local_dir).resolve()
    local_dir.mkdir(parents=True, exist_ok=True)
    s3, bucket = _client(), _bucket()

    remote = {}
    paginator = s3.get_paginator("list_objects_v2")
    for page in paginator.paginate(Bucket=bucket, Prefix=prefix):
        for obj in page.get("Contents", []):
            key = obj["Key"]
            if key.endswith("/"):
                continue
            rel = key[len(prefix):]
            if rel and ".." not in Path(rel).parts:
                remote[rel] = obj["Size"]

    downloaded = 0
    for rel, size in remote.items():
        dest = (local_dir / rel).resolve()
        if not dest.is_relative_to(local_dir):
            continue
        if dest.is_file() and dest.stat().st_size == size:
            continue
        dest.parent.mkdir(parents=True, exist_ok=True)
        s3.download_file(bucket, prefix + rel, str(dest))
        downloaded += 1

    uploaded = 0
    for p in local_dir.rglob("*"):
        if not p.is_file() or p.is_symlink():
            continue
        rel = p.relative_to(local_dir).as_posix()
        if rel not in remote:
            s3.upload_file(str(p), bucket, prefix + rel)
            uploaded += 1

    return downloaded, uploaded, f"R2 sync xong: tải về {downloaded}, đẩy lên {uploaded} file."
