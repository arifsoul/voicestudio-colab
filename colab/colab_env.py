"""Colab Secrets, GitHub auth, Drive persistence, and persistent API key helpers for VoiceStudio."""

from __future__ import annotations

import json
import os
import secrets
import subprocess
from pathlib import Path
from typing import Dict, Iterable, Optional

BASE_DIR = Path("/content/drive/MyDrive/voicestudio-colab")
REPO_DIR = BASE_DIR / "VoiceStudio"
DATA_DIR = BASE_DIR / "omnivoice_data"
HF_HOME_DIR = BASE_DIR / "hf_cache"
SECRETS_DIR = BASE_DIR / "secrets"
LOGS_DIR = BASE_DIR / "logs"

COLAB_SECRET_KEYS = (
    "GITHUB_AUTHTOKEN",
    "GITHUB_USERNAME",
    "HF_TOKEN",
    "NGROK_AUTHTOKEN",
    "NGROK_DOMAIN",
    "CLOUDFLARED_TOKEN",
    "OMNIVOICE_API_KEY",
)


def write_secure_json(path: Path, payload: dict) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    try:
        path.chmod(0o600)
    except OSError:
        pass
    return path


def load_colab_secrets(
    keys: Iterable[str] = COLAB_SECRET_KEYS,
    *,
    override_existing: bool = False,
) -> Dict[str, bool]:
    """Load secrets from google.colab.userdata into os.environ without printing raw values."""
    userdata = None
    try:
        from google.colab import userdata as _ud  # type: ignore

        userdata = _ud
    except Exception:
        userdata = None

    status: Dict[str, bool] = {}
    for key in keys:
        existing = os.environ.get(key, "").strip()
        if existing and not override_existing:
            status[key] = True
            continue
        if userdata is not None:
            try:
                val = userdata.get(key)
                if val and str(val).strip():
                    os.environ[key] = str(val).strip()
                    status[key] = True
                    continue
            except Exception:
                pass
        status[key] = bool(os.environ.get(key, "").strip())

    hf_tok = os.environ.get("HF_TOKEN", "").strip()
    if hf_tok:
        os.environ.setdefault("HUGGING_FACE_HUB_TOKEN", hf_tok)

    return status


def configure_github_auth(
    token: Optional[str] = None,
    username: Optional[str] = None,
) -> bool:
    """Configure git credential helper using GITHUB_USERNAME and GITHUB_AUTHTOKEN."""
    tok = (token or os.environ.get("GITHUB_AUTHTOKEN", "")).strip()
    user = (username or os.environ.get("GITHUB_USERNAME", "")).strip() or "x-access-token"
    if not tok:
        return False

    cred_file = Path.home() / ".git-credentials"
    existing_lines = []
    if cred_file.exists():
        existing_lines = [
            ln
            for ln in cred_file.read_text(encoding="utf-8", errors="ignore").splitlines()
            if "github.com" not in ln
        ]
    existing_lines.append(f"https://{user}:{tok}@github.com")
    cred_file.write_text("\n".join(existing_lines) + "\n", encoding="utf-8")
    try:
        cred_file.chmod(0o600)
    except OSError:
        pass

    subprocess.run(
        ["git", "config", "--global", "credential.helper", "store"],
        check=False,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    if username or os.environ.get("GITHUB_USERNAME", "").strip():
        subprocess.run(
            ["git", "config", "--global", "user.name", user],
            check=False,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
    return True


def apply_drive_persistence_env() -> Dict[str, str]:
    """Ensure Drive directories exist and configure VoiceStudio + HuggingFace env vars."""
    engines_dir = Path("/content/voicestudio_engines")
    uv_cache_dir = Path("/tmp/uv-cache")
    for d in (BASE_DIR, DATA_DIR, HF_HOME_DIR, HF_HOME_DIR / "hub", SECRETS_DIR, LOGS_DIR, engines_dir, uv_cache_dir):
        d.mkdir(parents=True, exist_ok=True)

    env_map = {
        "OMNIVOICE_DATA_DIR": str(DATA_DIR),
        # Sidecar engine venvs & .uv-cache need POSIX file locks/atomic persist
        # (Google Drive FUSE rejects them with EPERM); model weights still live on Drive HF_HOME.
        "OMNIVOICE_ENGINES_DIR": str(engines_dir),
        "UV_CACHE_DIR": str(uv_cache_dir),
        "UV_LINK_MODE": "copy",
        "HF_HOME": str(HF_HOME_DIR),
        "HF_HUB_CACHE": str(HF_HOME_DIR / "hub"),
        # Google Drive FUSE is more reliable without Xet chunk/flock IO.
        "HF_HUB_DISABLE_XET": "1",
        "OMNIVOICE_SERVER_MODE": "1",
        "OMNIVOICE_ANALYTICS_DISABLED": "1",
        "PYTHONUNBUFFERED": "1",
        "ORT_DISABLE_TELEMETRY": "1",
    }
    for k, v in env_map.items():
        os.environ[k] = v
    return env_map


def ensure_persistent_api_key(
    secrets_dir: Path = SECRETS_DIR,
    rotate: bool = False,
) -> str:
    """Return OMNIVOICE_API_KEY from Colab Secrets, persisted Drive file, or newly generated."""
    key_file = secrets_dir / "api_key.json"
    env_key = os.environ.get("OMNIVOICE_API_KEY", "").strip()

    if not rotate and env_key:
        write_secure_json(key_file, {"api_key": env_key})
        return env_key

    if not rotate and key_file.exists():
        try:
            saved = str(json.loads(key_file.read_text(encoding="utf-8")).get("api_key", "")).strip()
            if saved:
                os.environ["OMNIVOICE_API_KEY"] = saved
                return saved
        except Exception:
            pass

    new_key = secrets.token_urlsafe(32)
    write_secure_json(key_file, {"api_key": new_key})
    os.environ["OMNIVOICE_API_KEY"] = new_key
    return new_key
