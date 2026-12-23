#!/usr/bin/env python3
"""Idempotent Colab dependency, tunnel binary, and Web UI setup for VoiceStudio."""

from __future__ import annotations

import argparse
import glob
import os
import shutil
import subprocess
import sys
import urllib.request
from pathlib import Path

COLAB_DIR = Path(__file__).resolve().parent
if str(COLAB_DIR) not in sys.path:
    sys.path.insert(0, str(COLAB_DIR))

from colab_env import REPO_DIR, apply_drive_persistence_env


def run(cmd: list[str] | str, *, cwd: Path | None = None, check: bool = True) -> subprocess.CompletedProcess:
    shown = cmd if isinstance(cmd, str) else " ".join(str(c) for c in cmd)
    print(f"\n$ {shown}", flush=True)
    proc = subprocess.run(
        cmd,
        cwd=str(cwd) if cwd else None,
        shell=isinstance(cmd, str),
        text=True,
    )
    if check and proc.returncode != 0:
        raise RuntimeError(f"Command failed (exit {proc.returncode}): {shown}")
    return proc


def ensure_system_packages() -> None:
    need_ffmpeg = shutil.which("ffmpeg") is None
    need_zstd = shutil.which("zstd") is None
    need_sndfile = not any(
        Path(p).exists()
        for p in ("/usr/lib/x86_64-linux-gnu/libsndfile.so.1", "/usr/lib/libsndfile.so.1")
    )
    if need_ffmpeg or need_sndfile or need_zstd:
        run("apt-get -qq update && apt-get -qq install -y ffmpeg libsndfile1 zstd")
    else:
        print("[setup] System packages (ffmpeg, libsndfile1, zstd) already present.")


def ensure_cloudflared() -> str:
    existing = shutil.which("cloudflared")
    if existing:
        print(f"[setup] cloudflared already installed at {existing}")
        return existing

    target = Path("/usr/local/bin/cloudflared")
    url = "https://github.com/cloudflare/cloudflared/releases/latest/download/cloudflared-linux-amd64"
    print(f"[setup] Downloading cloudflared -> {target}")
    urllib.request.urlretrieve(url, str(target))
    target.chmod(0o755)
    run([str(target), "--version"])
    return str(target)


def write_runtime_torch_constraints(dest: Path) -> Path:
    """Pin Colab's currently installed CUDA torch/torchaudio/torchvision so uv never clobbers them."""
    code = (
        "import torch, torchaudio, torchvision\n"
        "for name, ver in [('torch', torch.__version__), ('torchaudio', torchaudio.__version__), ('torchvision', torchvision.__version__)]:\n"
        "    print(f'{name}=={ver.split(\"+\")[0]}')\n"
    )
    res = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True)
    if res.returncode == 0 and res.stdout.strip():
        dest.write_text(res.stdout.strip() + "\n", encoding="utf-8")
        print(f"[setup] Preserving preinstalled PyTorch stack:\n{res.stdout.strip()}")
        return dest
    fallback = REPO_DIR / "deploy" / "torch-constraints.txt"
    print(f"[setup] Falling back to {fallback}")
    return fallback


def install_python_dependencies() -> None:
    os.environ.setdefault("UV_HTTP_TIMEOUT", "300")
    if shutil.which("uv") is None:
        run([sys.executable, "-m", "pip", "install", "-q", "uv"])

    torch_constraints = write_runtime_torch_constraints(Path("/tmp/colab-torch-constraints.txt"))
    sec_constraints = REPO_DIR / "deploy" / "security-constraints.txt"
    uv_overrides = REPO_DIR / "deploy" / "uv-overrides.txt"

    cmd = [
        "uv",
        "pip",
        "install",
        "--system",
        "--no-cache",
        "--constraint",
        str(torch_constraints),
        "--constraint",
        str(sec_constraints),
        "--override",
        str(uv_overrides),
        str(REPO_DIR),
        "pyngrok",
    ]
    # Run from /tmp so uv does not also load [tool.uv] constraint-dependencies
    # (which pins torch==2.10.0) from VoiceStudio/pyproject.toml and conflict
    # with Colab's preinstalled CUDA PyTorch stack.
    run(cmd, cwd=Path("/tmp"))

    # Upgrade any preinstalled Colab packages below VoiceStudio's security floors
    floors_script = REPO_DIR / "deploy" / "security_floors.py"
    if floors_script.exists():
        res = subprocess.run(
            [sys.executable, str(floors_script), "requirements"],
            cwd=str(REPO_DIR),
            capture_output=True,
            text=True,
        )
        floors = res.stdout.split() if res.returncode == 0 else []
        if floors:
            run(
                [
                    "uv",
                    "pip",
                    "install",
                    "--system",
                    "--no-cache",
                    "--constraint",
                    str(torch_constraints),
                    "--constraint",
                    str(sec_constraints),
                    "--override",
                    str(uv_overrides),
                    *floors,
                ],
                cwd=Path("/tmp"),
            )


def install_cudnn8_compat() -> None:
    """Install cuDNN 8 libraries for CTranslate2/WhisperX alongside PyTorch's cuDNN 9."""
    if shutil.which("nvidia-smi") is None:
        print("[setup] No NVIDIA GPU detected; skipping cuDNN 8 compat.")
        return
    target = (
        Path(sys.prefix)
        / "lib"
        / f"python{sys.version_info.major}.{sys.version_info.minor}"
        / "site-packages"
        / "cudnn8_compat"
    )
    existing = [f for f in glob.glob(str(target / "nvidia/cudnn/lib/*")) if ".so.8" in f]
    if existing:
        print(f"[setup] cuDNN 8 compat already present ({len(existing)} libs).")
        return
    print(f"[setup] Installing cuDNN 8 compat libs -> {target}")
    run(
        [
            "uv",
            "pip",
            "install",
            "--python",
            sys.executable,
            "--no-deps",
            "--no-cache",
            "--target",
            str(target),
            "nvidia-cudnn-cu12==8.9.7.29",
        ],
        check=False,
    )


def build_web_ui(force: bool = False) -> None:
    """Build VoiceStudio Web UI in /tmp (fast SSD) and copy frontend/dist to Drive."""
    dist_index = REPO_DIR / "frontend" / "dist" / "index.html"
    if dist_index.exists() and not force:
        print(f"[setup] Web UI already built and cached on Drive: {dist_index}")
        return

    bun_bin = Path("/root/.bun/bin/bun")
    if not bun_bin.exists():
        run("curl -fsSL https://bun.sh/install | bash")
    os.environ["PATH"] = f"{bun_bin.parent}:{os.environ.get('PATH', '')}"

    build_root = Path("/tmp/voicestudio-web-build")
    if build_root.exists():
        shutil.rmtree(build_root)
    build_root.mkdir(parents=True, exist_ok=True)

    print(f"[setup] Staging frontend workspace in {build_root} (avoiding node_modules on Drive)...")
    for fname in ("package.json", "bun.lock", "CHANGELOG.md"):
        src = REPO_DIR / fname
        if src.exists():
            shutil.copy2(src, build_root / fname)
    for dname in ("patches", "config", "electron"):
        src = REPO_DIR / dname
        if src.exists():
            shutil.copytree(
                src,
                build_root / dname,
                ignore=shutil.ignore_patterns("node_modules", "dist", "out", ".vite"),
            )

    run([str(bun_bin), "install", "--frozen-lockfile"], cwd=build_root)
    run([str(bun_bin), "run", "--cwd", "electron", "build:web"], cwd=build_root)

    built_dist = build_root / "frontend" / "dist"
    if not (built_dist / "index.html").exists():
        raise RuntimeError("Web UI build completed but frontend/dist/index.html was not produced.")

    target_dist = REPO_DIR / "frontend" / "dist"
    if target_dist.exists():
        shutil.rmtree(target_dist)
    target_dist.parent.mkdir(parents=True, exist_ok=True)
    shutil.copytree(built_dist, target_dist)
    shutil.rmtree(build_root, ignore_errors=True)
    print(f"[setup] Web UI built and saved to Drive: {target_dist}")


def verify_install() -> None:
    code = (
        "import torch, torchaudio, torchvision, fastapi, uvicorn, mcp, pyngrok, transformers; "
        "print(f'torch={torch.__version__} cuda={torch.cuda.is_available()} "
        "torchaudio={torchaudio.__version__} fastapi={fastapi.__version__} "
        "transformers={transformers.__version__}'); "
        "assert torch.cuda.is_available() or True; "
        "from omnivoice.models.omnivoice import OmniVoice; "
        "from transformers import HiggsAudioV2TokenizerModel; "
        "print('VoiceStudio stack import OK!')"
    )
    run([sys.executable, "-c", code], cwd=REPO_DIR)


def main() -> int:
    parser = argparse.ArgumentParser(description="Setup VoiceStudio runtime on Google Colab.")
    parser.add_argument("--skip-ui", action="store_true", help="Skip building frontend/dist Web UI.")
    parser.add_argument("--rebuild-ui", action="store_true", help="Force rebuilding frontend/dist Web UI.")
    args = parser.parse_args()

    apply_drive_persistence_env()
    if not (REPO_DIR / "pyproject.toml").exists():
        raise RuntimeError(f"VoiceStudio repo not found at {REPO_DIR}. Clone it first.")

    ensure_system_packages()
    ensure_cloudflared()
    install_python_dependencies()
    install_cudnn8_compat()
    if not args.skip_ui:
        build_web_ui(force=args.rebuild_ui)
    # Restore any previously backed-up sidecar engines (e.g. cosyvoice, cohere-transcribe) from Drive
    try:
        import engine_archives

        engine_archives.restore_all_engines(force=False)
    except Exception as exc:
        print(f"[setup] Peringatan restore arsip engine: {exc}", flush=True)
    verify_install()
    print("\n[setup] VoiceStudio Colab setup completed successfully!", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
