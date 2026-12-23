#!/usr/bin/env python3
"""
Fast Google Drive archive backup & restore for VoiceStudio sidecar engines.

Sidecar engines (CosyVoice 3, Cohere Transcribe, VoxCPM2, etc.) live on Colab's
local SSD (`/content/voicestudio_engines`) so `uv` venvs avoid Google Drive FUSE
POSIX lock/hardlink limits and run at full SSD speed.

This helper packs each installed engine into a single `.tar.zst` archive stored
permanently in `/content/drive/MyDrive/voicestudio-colab/engine_archives/` and
restores all archived engines automatically on new Colab sessions.
"""

from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

COLAB_DIR = Path(__file__).resolve().parent
if str(COLAB_DIR) not in sys.path:
    sys.path.insert(0, str(COLAB_DIR))

from colab_env import BASE_DIR

ARCHIVES_DIR = BASE_DIR / "engine_archives"
ENGINES_DIR = Path(os.environ.get("OMNIVOICE_ENGINES_DIR", "/content/voicestudio_engines"))


def ensure_zstd() -> bool:
    if shutil.which("zstd"):
        return True
    try:
        subprocess.run(
            "apt-get -qq update && apt-get -qq install -y zstd",
            shell=True,
            check=False,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
    except Exception:
        pass
    return shutil.which("zstd") is not None


def backup_engine(engine_id: str) -> Path:
    src_dir = ENGINES_DIR / engine_id
    if not src_dir.is_dir():
        raise FileNotFoundError(f"Engine directory tidak ditemukan di SSD lokal: {src_dir}")

    ARCHIVES_DIR.mkdir(parents=True, exist_ok=True)
    use_zstd = ensure_zstd()
    ext = ".tar.zst" if use_zstd else ".tar.gz"
    tmp_archive = Path(f"/tmp/{engine_id}{ext}")
    final_archive = ARCHIVES_DIR / f"{engine_id}{ext}"

    if tmp_archive.exists():
        tmp_archive.unlink()

    t0 = time.time()
    print(f"[archive] Mengompresi engine '{engine_id}' ({src_dir}) -> {tmp_archive} ...", flush=True)
    if use_zstd:
        cmd = [
            "tar",
            "--exclude=.uv-cache",
            "-I",
            "zstd -T0 -1",
            "-cf",
            str(tmp_archive),
            "-C",
            str(ENGINES_DIR),
            engine_id,
        ]
    else:
        cmd = [
            "tar",
            "--exclude=.uv-cache",
            "-czf",
            str(tmp_archive),
            "-C",
            str(ENGINES_DIR),
            engine_id,
        ]
    res = subprocess.run(cmd, text=True)
    if res.returncode != 0:
        if tmp_archive.exists():
            tmp_archive.unlink()
        raise RuntimeError(f"Gagal membuat arsip untuk {engine_id} (exit {res.returncode})")

    size_gb = tmp_archive.stat().st_size / (1024 ** 3)
    print(f"[archive] Kompresi selesai ({size_gb:.2f} GB, {time.time() - t0:.1f}s). Menyalin ke Google Drive ...", flush=True)

    t1 = time.time()
    tmp_drive = ARCHIVES_DIR / f".{engine_id}{ext}.tmp"
    shutil.copy2(tmp_archive, tmp_drive)
    os.replace(tmp_drive, final_archive)
    tmp_archive.unlink(missing_ok=True)

    # Clean up alternate extension if one existed from an earlier run
    other_ext = ".tar.gz" if use_zstd else ".tar.zst"
    (ARCHIVES_DIR / f"{engine_id}{other_ext}").unlink(missing_ok=True)

    print(
        f"[archive] Backup selesai -> {final_archive} ({size_gb:.2f} GB, salin {time.time() - t1:.1f}s).",
        flush=True,
    )
    return final_archive


def restore_engine(archive_path: Path, force: bool = False) -> str | None:
    name = archive_path.name
    if name.endswith(".tar.zst"):
        engine_id = name[: -len(".tar.zst")]
        is_zstd = True
    elif name.endswith(".tar.gz"):
        engine_id = name[: -len(".tar.gz")]
        is_zstd = False
    else:
        return None

    target_dir = ENGINES_DIR / engine_id
    if target_dir.is_dir() and not force:
        print(f"[archive] Engine '{engine_id}' sudah ada di {target_dir} — skip restore.", flush=True)
        return engine_id

    ENGINES_DIR.mkdir(parents=True, exist_ok=True)
    if target_dir.exists() and force:
        shutil.rmtree(target_dir)

    if is_zstd and not ensure_zstd():
        raise RuntimeError(f"zstd diperlukan untuk mengekstrak {archive_path}")

    t0 = time.time()
    size_gb = archive_path.stat().st_size / (1024 ** 3)
    print(f"[archive] Me-restore engine '{engine_id}' ({size_gb:.2f} GB) dari Drive -> {ENGINES_DIR} ...", flush=True)
    cmd = (
        ["tar", "-I", "zstd -T0 -d", "-xf", str(archive_path), "-C", str(ENGINES_DIR)]
        if is_zstd
        else ["tar", "-xzf", str(archive_path), "-C", str(ENGINES_DIR)]
    )
    res = subprocess.run(cmd, text=True)
    if res.returncode != 0:
        raise RuntimeError(f"Gagal mengekstrak {archive_path} (exit {res.returncode})")

    print(f"[archive] Restore '{engine_id}' selesai dalam {time.time() - t0:.1f}s.", flush=True)
    return engine_id


def restore_all_engines(force: bool = False) -> list[str]:
    if not ARCHIVES_DIR.is_dir():
        print(f"[archive] Belum ada arsip engine di {ARCHIVES_DIR}.", flush=True)
        return []
    archives = sorted(
        p for p in ARCHIVES_DIR.iterdir()
        if p.is_file() and not p.name.startswith(".") and p.name.endswith((".tar.zst", ".tar.gz"))
    )
    if not archives:
        print(f"[archive] Tidak ada arsip engine di {ARCHIVES_DIR}.", flush=True)
        return []

    restored: list[str] = []
    for arc in archives:
        eid = restore_engine(arc, force=force)
        if eid:
            restored.append(eid)
    return restored


def list_status() -> None:
    print(f"Local SSD engines ({ENGINES_DIR}):")
    if ENGINES_DIR.is_dir():
        dirs = sorted(p.name for p in ENGINES_DIR.iterdir() if p.is_dir() and not p.name.startswith("."))
        print(" ", ", ".join(dirs) if dirs else "(kosong)")
    else:
        print("  (belum ada)")

    print(f"\nGoogle Drive engine archives ({ARCHIVES_DIR}):")
    if ARCHIVES_DIR.is_dir():
        arcs = sorted(
            p for p in ARCHIVES_DIR.iterdir()
            if p.is_file() and not p.name.startswith(".") and p.name.endswith((".tar.zst", ".tar.gz"))
        )
        if arcs:
            for p in arcs:
                print(f"  - {p.name:30s} ({p.stat().st_size / (1024 ** 3):.2f} GB)")
        else:
            print("  (kosong)")
    else:
        print("  (belum ada)")


def main() -> int:
    parser = argparse.ArgumentParser(description="Backup/restore VoiceStudio sidecar engines to/from Google Drive.")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_bk = sub.add_parser("backup", help="Archive an installed engine from local SSD to Google Drive.")
    p_bk.add_argument("engine_id")

    p_rs = sub.add_parser("restore", help="Restore all (or one) archived engines from Drive to local SSD.")
    p_rs.add_argument("engine_id", nargs="?", default=None)
    p_rs.add_argument("--force", action="store_true")

    sub.add_parser("list", help="List local engines and Drive archives.")

    args = parser.parse_args()
    if args.cmd == "backup":
        backup_engine(args.engine_id)
    elif args.cmd == "restore":
        if args.engine_id:
            for ext in (".tar.zst", ".tar.gz"):
                p = ARCHIVES_DIR / f"{args.engine_id}{ext}"
                if p.exists():
                    restore_engine(p, force=args.force)
                    return 0
            raise FileNotFoundError(f"Arsip untuk '{args.engine_id}' tidak ditemukan di {ARCHIVES_DIR}")
        else:
            restore_all_engines(force=args.force)
    elif args.cmd == "list":
        list_status()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
