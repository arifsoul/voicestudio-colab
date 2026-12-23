#!/usr/bin/env python3
"""Download and verify required VoiceStudio TTS models into persistent Google Drive HF cache."""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

COLAB_DIR = Path(__file__).resolve().parent
if str(COLAB_DIR) not in sys.path:
    sys.path.insert(0, str(COLAB_DIR))

from colab_env import HF_HOME_DIR, apply_drive_persistence_env, load_colab_secrets

REQUIRED_TTS_REPO = "k2-fsa/OmniVoice"
REQUIRED_TTS_FILES = (
    "config.json",
    "tokenizer.json",
    "model.safetensors",
    "audio_tokenizer/config.json",
    "audio_tokenizer/model.safetensors",
    "audio_tokenizer/preprocessor_config.json",
)
OPTIONAL_ASR_REPO = "Systran/faster-whisper-large-v3"


def download_repo(repo_id: str, expected_files: tuple[str, ...] = ()) -> Path:
    from huggingface_hub import snapshot_download

    token = os.environ.get("HF_TOKEN", "").strip() or None
    print(f"\n[models] Downloading / verifying {repo_id} -> {HF_HOME_DIR / 'hub'} ...", flush=True)
    snap_path = Path(
        snapshot_download(
            repo_id=repo_id,
            cache_dir=str(HF_HOME_DIR / "hub"),
            token=token,
        )
    )
    print(f"[models] Cached snapshot: {snap_path}")

    missing = []
    total_bytes = 0
    for rel in expected_files:
        fp = snap_path / rel
        if not fp.exists():
            missing.append(rel)
        else:
            sz = fp.stat().st_size
            total_bytes += sz
            print(f"  [OK] {rel:42s} ({sz / (1024 ** 2):7.2f} MB)")
    if missing:
        raise RuntimeError(f"Model {repo_id} tidak lengkap, file hilang: {missing}")

    if not expected_files:
        for p in snap_path.rglob("*"):
            if p.is_file():
                total_bytes += p.stat().st_size
    print(f"[models] {repo_id} siap! Total ukuran terverifikasi: {total_bytes / (1024 ** 3):.2f} GB", flush=True)
    return snap_path


def main() -> int:
    load_colab_secrets()
    apply_drive_persistence_env()

    parser = argparse.ArgumentParser(description="Download required VoiceStudio models to Google Drive.")
    parser.add_argument(
        "--with-asr",
        action="store_true",
        help=f"Also pre-download optional ASR model ({OPTIONAL_ASR_REPO}, ~2.9 GB) for reference transcription/dubbing.",
    )
    args = parser.parse_args()

    download_repo(REQUIRED_TTS_REPO, REQUIRED_TTS_FILES)
    if args.with_asr:
        download_repo(OPTIONAL_ASR_REPO)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
