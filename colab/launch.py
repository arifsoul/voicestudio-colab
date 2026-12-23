#!/usr/bin/env python3
"""
Google Colab Production Launcher for VoiceStudio (API + Web UI + Mounted Streamable HTTP MCP).

Supports:
  - ngrok (using NGROK_AUTHTOKEN + optional static NGROK_DOMAIN)
  - cloudflared (Cloudflare Quick Tunnel, no account required)
  - cloudflared-named (optional permanent Cloudflare Named Tunnel with CLOUDFLARED_TOKEN)
  - none (local / Colab proxy only)

Starts the tunnel first so the exact public hostname is known before booting Uvicorn,
configures OMNIVOICE_MCP_ALLOWED_HOSTS / OMNIVOICE_ALLOWED_ORIGINS / OMNIVOICE_API_KEY,
verifies local + public /health and public /mcp/ Streamable HTTP, and writes ready-to-use
MCP client config files into Google Drive.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import time
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional
from urllib.parse import urlsplit

import httpx

COLAB_DIR = Path(__file__).resolve().parent
if str(COLAB_DIR) not in sys.path:
    sys.path.insert(0, str(COLAB_DIR))

from colab_env import (
    BASE_DIR,
    DATA_DIR,
    HF_HOME_DIR,
    LOGS_DIR,
    REPO_DIR,
    SECRETS_DIR,
    apply_drive_persistence_env,
    configure_github_auth,
    ensure_persistent_api_key,
    load_colab_secrets,
    write_secure_json,
)

TRYCLOUDFLARE_RE = re.compile(r"https://[a-zA-Z0-9-]+\.trycloudflare\.com")
NGROK_HEADERS = {"ngrok-skip-browser-warning": "true"}


def _read_cmdline_args(pid: int) -> list[str]:
    try:
        cmdline_path = Path(f"/proc/{pid}/cmdline")
        if not cmdline_path.exists():
            return []
        raw = cmdline_path.read_bytes().split(b"\x00")
        return [part.decode("utf-8", errors="ignore") for part in raw if part]
    except Exception:
        return []


def _pid_matches(pid: int, keywords: tuple[str, ...]) -> bool:
    args = _read_cmdline_args(pid)
    if not args:
        return False
    exe = Path(args[0]).name.lower()
    cmdline = " ".join(args).lower()
    if any(kw in exe for kw in keywords):
        return True
    # Also match `python3 -m uvicorn ...`
    if "python" in exe and any(kw in cmdline for kw in keywords):
        return True
    return False


def _ancestor_pids() -> set[int]:
    pids = {os.getpid(), os.getppid()}
    cur = os.getppid()
    for _ in range(16):
        if cur <= 1:
            break
        try:
            stat = Path(f"/proc/{cur}/stat").read_text(encoding="utf-8", errors="ignore")
            ppid = int(stat.rsplit(")", 1)[1].split()[1])
            pids.add(ppid)
            cur = ppid
        except Exception:
            break
    return pids


def _stop_pid(pid: int, keywords: tuple[str, ...], timeout: float = 5.0) -> bool:
    if not pid or pid in _ancestor_pids() or not _pid_matches(pid, keywords):
        return False
    try:
        os.kill(pid, signal.SIGTERM)
    except ProcessLookupError:
        return False
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return True
        time.sleep(0.2)
    try:
        os.kill(pid, signal.SIGKILL)
    except ProcessLookupError:
        pass
    return True


def stop_previous_processes(conn_file: Path, port: int) -> None:
    stopped = False
    protected = _ancestor_pids()
    if conn_file.exists():
        try:
            prev = json.loads(conn_file.read_text(encoding="utf-8"))
            if isinstance(prev.get("tunnel_pid"), int):
                if _stop_pid(prev["tunnel_pid"], ("ngrok", "cloudflared")):
                    print(f"[launcher] Stopped previous tunnel (pid={prev['tunnel_pid']}).", flush=True)
                    stopped = True
            if isinstance(prev.get("server_pid"), int):
                if _stop_pid(prev["server_pid"], ("uvicorn", "backend.main", "main:app")):
                    print(f"[launcher] Stopped previous VoiceStudio server (pid={prev['server_pid']}).", flush=True)
                    stopped = True
        except Exception:
            pass

    # Clean up any stray uvicorn on target port or stray tunnel processes (match actual exe, never shells)
    if Path("/proc").exists():
        for entry in Path("/proc").iterdir():
            if not entry.name.isdigit():
                continue
            pid = int(entry.name)
            if pid in protected:
                continue
            args = _read_cmdline_args(pid)
            if not args:
                continue
            exe = Path(args[0]).name.lower()
            cmdline = " ".join(args).lower()
            if exe == "ngrok" and ("http" in args or "start" in args):
                if _stop_pid(pid, ("ngrok",), timeout=3.0):
                    print(f"[launcher] Stopped orphaned ngrok (pid={pid}).", flush=True)
                    stopped = True
            elif exe == "cloudflared" and "tunnel" in args:
                if _stop_pid(pid, ("cloudflared",), timeout=3.0):
                    print(f"[launcher] Stopped orphaned cloudflared (pid={pid}).", flush=True)
                    stopped = True
            elif "python" in exe and "uvicorn" in cmdline and ("backend.main:app" in cmdline or f"--port {port}" in cmdline):
                if _stop_pid(pid, ("uvicorn",), timeout=3.0):
                    print(f"[launcher] Stopped orphaned uvicorn (pid={pid}).", flush=True)
                    stopped = True

    if stopped:
        time.sleep(0.5)


def ensure_ngrok_binary() -> str:
    try:
        from pyngrok import conf, installer

        cfg = conf.get_default()
        ngrok_path = cfg.ngrok_path
        if not os.path.exists(ngrok_path):
            print("[launcher] Installing ngrok binary via pyngrok...")
            installer.install_ngrok(ngrok_path)
        if os.path.exists(ngrok_path):
            return str(ngrok_path)
    except Exception:
        pass

    existing = shutil.which("ngrok")
    if existing:
        return existing
    raise RuntimeError("ngrok binary tidak ditemukan. Jalankan setup_colab.py atau `pip install pyngrok`.")


def ensure_cloudflared_binary() -> str:
    existing = shutil.which("cloudflared")
    if existing:
        return existing
    target = Path("/usr/local/bin/cloudflared")
    if not os.access(target.parent, os.W_OK):
        target = BASE_DIR / "bin" / "cloudflared"
        target.parent.mkdir(parents=True, exist_ok=True)
    print(f"[launcher] Downloading cloudflared -> {target}...")
    url = "https://github.com/cloudflare/cloudflared/releases/latest/download/cloudflared-linux-amd64"
    urllib.request.urlretrieve(url, str(target))
    target.chmod(0o755)
    return str(target)


def _extract_ngrok_log_error(log_path: Path) -> str:
    if not log_path.exists():
        return ""
    lines = log_path.read_text(encoding="utf-8", errors="ignore").splitlines()
    errors: list[str] = []
    for raw in lines[-40:]:
        raw = raw.strip()
        if not raw:
            continue
        try:
            item = json.loads(raw)
            lvl = str(item.get("lvl", "")).lower()
            err = item.get("err") or item.get("error")
            msg = item.get("msg", "")
            if lvl in {"eror", "error", "crit"} or err:
                errors.append(f"{msg}: {err}" if err else str(msg))
        except Exception:
            if "err" in raw.lower() or "error" in raw.lower():
                errors.append(raw)
    return "\n".join(errors[-5:] if errors else lines[-10:])


def start_ngrok(
    port: int,
    authtoken: Optional[str],
    domain: Optional[str],
    log_path: Path,
    daemon: bool = False,
    timeout: float = 30.0,
) -> tuple[subprocess.Popen, str]:
    ngrok_bin = ensure_ngrok_binary()
    token = (authtoken or "").strip()

    if token:
        cfg_res = subprocess.run(
            [ngrok_bin, "config", "add-authtoken", token],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
            text=True,
        )
        if cfg_res.returncode != 0:
            raise RuntimeError(f"Gagal konfigurasi NGROK_AUTHTOKEN: {cfg_res.stderr.strip()}")
    else:
        default_cfg = Path.home() / ".config" / "ngrok" / "ngrok.yml"
        has_saved = default_cfg.exists() and "authtoken:" in default_cfg.read_text(encoding="utf-8", errors="ignore")
        if not has_saved:
            raise RuntimeError(
                "NGROK_AUTHTOKEN belum di-set! Simpan NGROK_AUTHTOKEN di Colab Secrets atau gunakan --tunnel cloudflared."
            )

    log_path.parent.mkdir(parents=True, exist_ok=True)
    log_path.write_text("", encoding="utf-8")

    cmd = [
        ngrok_bin,
        "http",
        f"http://127.0.0.1:{port}",
        "--log",
        str(log_path),
        "--log-format",
        "json",
        "--log-level",
        "info",
    ]
    if domain and domain.strip():
        clean_domain = domain.strip()
        if not clean_domain.startswith(("http://", "https://")):
            clean_domain = f"https://{clean_domain}"
        cmd.extend(["--url", clean_domain])

    env = os.environ.copy()
    if token:
        env["NGROK_AUTHTOKEN"] = token

    proc = subprocess.Popen(
        cmd,
        env=env,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=daemon,
    )

    deadline = time.time() + timeout
    last_err = ""
    while time.time() < deadline:
        if proc.poll() is not None:
            detail = _extract_ngrok_log_error(log_path)
            raise RuntimeError(f"ngrok berhenti (exit {proc.returncode}). Log:\n{detail}")
        try:
            resp = httpx.get("http://127.0.0.1:4040/api/tunnels", timeout=2.0)
            if resp.status_code == 200:
                tunnels = resp.json().get("tunnels", [])
                https_urls = [
                    str(t.get("public_url"))
                    for t in tunnels
                    if str(t.get("public_url", "")).startswith("https://")
                ]
                if https_urls:
                    return proc, https_urls[0].rstrip("/")
                if tunnels and tunnels[0].get("public_url"):
                    url = str(tunnels[0]["public_url"]).replace("http://", "https://", 1).rstrip("/")
                    return proc, url
        except Exception as exc:
            last_err = str(exc)
        time.sleep(0.5)

    detail = _extract_ngrok_log_error(log_path)
    proc.terminate()
    raise RuntimeError(f"Timed out menunggu ngrok URL ({last_err}). Log:\n{detail}")


def start_cloudflared_quick(
    port: int,
    log_path: Path,
    daemon: bool = False,
    timeout: float = 45.0,
) -> tuple[subprocess.Popen, str]:
    cf_bin = ensure_cloudflared_binary()
    cmd = [cf_bin, "tunnel", "--url", f"http://127.0.0.1:{port}", "--no-autoupdate"]
    log_path.parent.mkdir(parents=True, exist_ok=True)
    log_fh = open(log_path, "w", encoding="utf-8")
    proc = subprocess.Popen(
        cmd,
        stdin=subprocess.DEVNULL,
        stdout=log_fh,
        stderr=subprocess.STDOUT,
        start_new_session=daemon,
    )
    log_fh.close()

    deadline = time.time() + timeout
    while time.time() < deadline:
        if log_path.exists():
            content = log_path.read_text(encoding="utf-8", errors="ignore")
            match = TRYCLOUDFLARE_RE.search(content)
            if match:
                return proc, match.group(0).rstrip("/")
        if proc.poll() is not None:
            snippet = log_path.read_text(encoding="utf-8", errors="ignore")[-1000:] if log_path.exists() else ""
            raise RuntimeError(f"cloudflared berhenti (exit {proc.returncode}). Log:\n{snippet}")
        time.sleep(0.5)

    proc.terminate()
    raise RuntimeError("Timed out menunggu Cloudflare Quick Tunnel URL.")


def start_cloudflared_named(token: str, log_path: Path, daemon: bool = False) -> subprocess.Popen:
    cf_bin = ensure_cloudflared_binary()
    cmd = [cf_bin, "tunnel", "--no-autoupdate", "run", "--token", token]
    log_path.parent.mkdir(parents=True, exist_ok=True)
    log_fh = open(log_path, "w", encoding="utf-8")
    proc = subprocess.Popen(
        cmd,
        stdin=subprocess.DEVNULL,
        stdout=log_fh,
        stderr=subprocess.STDOUT,
        start_new_session=daemon,
    )
    log_fh.close()
    return proc


def wait_for_health(base_url: str, server_proc: subprocess.Popen, log_path: Path, timeout: float = 300.0) -> dict:
    deadline = time.time() + timeout
    last_err = ""
    while time.time() < deadline:
        if server_proc.poll() is not None:
            tail = log_path.read_text(encoding="utf-8", errors="ignore")[-2000:] if log_path.exists() else ""
            raise RuntimeError(
                f"VoiceStudio server berhenti sebelum siap (exit {server_proc.returncode}).\n"
                f"Log ({log_path}):\n{tail}"
            )
        try:
            resp = httpx.get(f"{base_url.rstrip('/')}/health", timeout=5.0)
            if resp.status_code == 200:
                return resp.json()
            last_err = f"HTTP {resp.status_code}"
        except Exception as exc:
            last_err = str(exc)
        time.sleep(2.0)
    tail = log_path.read_text(encoding="utf-8", errors="ignore")[-1200:] if log_path.exists() else ""
    raise RuntimeError(f"Server tidak healthy di {base_url}/health dalam {timeout}s ({last_err}).\nLog:\n{tail}")


def ensure_model_license_accepted(local_url: str, api_key: str, repo_id: str = "k2-fsa/OmniVoice") -> dict:
    """Accept VoiceStudio model license via official admin API if not already accepted."""
    headers = {"Authorization": f"Bearer {api_key}"} if api_key else {}
    r_status = httpx.get(
        f"{local_url.rstrip('/')}/models/licenses/acceptance/{repo_id}",
        headers=headers,
        timeout=10.0,
    )
    r_status.raise_for_status()
    info = r_status.json()
    if info.get("accepted"):
        return info
    fp = info.get("fingerprint")
    if not fp:
        return info
    r_acc = httpx.post(
        f"{local_url.rstrip('/')}/models/licenses/accept",
        headers=headers,
        json={"repo_id": repo_id, "fingerprint": fp, "accepted": True},
        timeout=10.0,
    )
    r_acc.raise_for_status()
    return r_acc.json()


def verify_public_endpoints(
    public_url: str,
    api_key: str,
    require_mcp_key: bool,
    tunnel_proc: Optional[subprocess.Popen],
) -> dict:
    """Verify both /health and Streamable HTTP /mcp/ initialize over the public tunnel URL."""
    result = {"health_ok": False, "mcp_ok": False, "mcp_status": None, "mcp_detail": ""}

    # Force IPv4 on Colab VMs where AAAA records (e.g. trycloudflare.com) fail with ENETUNREACH
    transport = httpx.HTTPTransport(local_address="0.0.0.0")

    # 1. Public /health
    last_err = ""
    with httpx.Client(transport=transport, timeout=8.0) as client:
        for _ in range(20):
            if tunnel_proc and tunnel_proc.poll() is not None:
                raise RuntimeError(f"Tunnel process exited unexpectedly (code={tunnel_proc.returncode}).")
            try:
                r = client.get(f"{public_url}/health", headers=NGROK_HEADERS)
                if r.status_code == 200:
                    result["health_ok"] = True
                    break
                last_err = f"HTTP {r.status_code}: {r.text[:200]}"
            except Exception as exc:
                last_err = str(exc)
            time.sleep(1.5)
    if not result["health_ok"]:
        raise RuntimeError(f"Public tunnel {public_url}/health gagal diakses ({last_err}).")

    # 2. Public MCP Streamable HTTP initialize
    mcp_headers = {
        **NGROK_HEADERS,
        "Content-Type": "application/json",
        "Accept": "application/json, text/event-stream",
        "X-OmniVoice-Client-Id": "colab-healthcheck",
    }
    if require_mcp_key and api_key:
        mcp_headers["Authorization"] = f"Bearer {api_key}"

    init_payload = {
        "jsonrpc": "2.0",
        "id": 1,
        "method": "initialize",
        "params": {
            "protocolVersion": "2025-03-26",
            "capabilities": {},
            "clientInfo": {"name": "voicestudio-colab-verify", "version": "1.0.0"},
        },
    }
    try:
        with httpx.Client(transport=httpx.HTTPTransport(local_address="0.0.0.0"), timeout=15.0) as client:
            r_mcp = client.post(
                f"{public_url}/mcp/",
                headers=mcp_headers,
                json=init_payload,
            )
        result["mcp_status"] = r_mcp.status_code
        if r_mcp.status_code == 200 and ("protocolVersion" in r_mcp.text or "serverInfo" in r_mcp.text):
            result["mcp_ok"] = True
            result["mcp_detail"] = "Streamable HTTP MCP initialize OK"
        else:
            result["mcp_detail"] = r_mcp.text[:300]
    except Exception as exc:
        result["mcp_detail"] = str(exc)

    return result


def write_mcp_configs(public_url: str, api_key: str, require_mcp_key: bool) -> dict[str, Path]:
    mcp_url = f"{public_url}/mcp/"
    headers: dict[str, str] = {"X-OmniVoice-Client-Id": "antigravity"}
    if require_mcp_key and api_key:
        headers["Authorization"] = f"Bearer {api_key}"
    if "ngrok" in public_url:
        headers["ngrok-skip-browser-warning"] = "true"

    http_cfg_path = SECRETS_DIR / "mcp_http_config.json"
    http_cfg = {
        "mcpServers": {
            "voicestudio": {
                "url": mcp_url,
                "headers": headers,
            }
        }
    }
    write_secure_json(http_cfg_path, http_cfg)

    codex_cfg_path = SECRETS_DIR / "mcp_codex_config.toml"
    hdr_pairs = ", ".join(f'"{k}" = "{v}"' for k, v in headers.items())
    codex_toml = (
        "[mcp_servers.voicestudio]\n"
        f'url = "{mcp_url}"\n'
        f"http_headers = {{ {hdr_pairs} }}\n"
    )
    codex_cfg_path.write_text(codex_toml, encoding="utf-8")
    try:
        codex_cfg_path.chmod(0o600)
    except OSError:
        pass

    shim_cfg_path = SECRETS_DIR / "mcp_stdio_shim_config.json"
    shim_env = {
        "OMNIVOICE_URL": public_url,
        "OMNIVOICE_CLIENT_ID": "claude-code",
    }
    if api_key:
        shim_env["OMNIVOICE_API_KEY"] = api_key
    shim_cfg = {
        "mcpServers": {
            "voicestudio": {
                "command": "python3",
                "args": ["-m", "backend.mcp_shim"],
                "cwd": str(REPO_DIR),
                "env": shim_env,
            }
        }
    }
    write_secure_json(shim_cfg_path, shim_cfg)

    return {
        "http": http_cfg_path,
        "codex": codex_cfg_path,
        "stdio_shim": shim_cfg_path,
    }


def print_banner(
    public_url: str,
    local_url: str,
    api_key: str,
    tunnel_provider: str,
    health: dict,
    public_check: dict,
    conn_file: Path,
    mcp_files: dict[str, Path],
) -> None:
    line = "=" * 80
    has_ui = (REPO_DIR / "frontend" / "dist" / "index.html").exists()
    print(f"\n{line}")
    print("  VOICESTUDIO COLAB SERVER + MCP IS LIVE!")
    print(line)
    print(f"  TUNNEL PROVIDER : {tunnel_provider}")
    print(f"  PUBLIC URL      : {public_url}")
    if has_ui:
        print(f"  WEB UI          : {public_url}/")
    print(f"  MCP STREAMABLE  : {public_url}/mcp/")
    print(f"  API DOCS        : {public_url}/docs")
    print(f"  LOCAL URL       : {local_url}")
    print(f"  API KEY         : {api_key}")
    print(f"  DEVICE / GPU    : {health.get('device')} (status={health.get('status')})")
    print(f"  HF CACHE (DRIVE): {HF_HOME_DIR}")
    print(f"  DATA DIR (DRIVE): {DATA_DIR}")
    print(f"  PUBLIC /health  : {'OK' if public_check.get('health_ok') else 'CHECK'}")
    print(f"  PUBLIC /mcp/    : {'OK' if public_check.get('mcp_ok') else public_check.get('mcp_detail')}")
    print(f"  CONNECTION JSON : {conn_file}")
    print(f"  MCP HTTP CONFIG : {mcp_files['http']}")
    print(f"  MCP CODEX TOML  : {mcp_files['codex']}")
    print(line)
    print("\n--- MCP Client Config (Streamable HTTP - siap copy-paste) ---")
    print(mcp_files["http"].read_text(encoding="utf-8"))
    print(line, flush=True)


def main() -> int:
    load_colab_secrets()
    configure_github_auth()
    apply_drive_persistence_env()

    default_tunnel = os.environ.get("VOICESTUDIO_TUNNEL_PROVIDER", "").strip().lower()
    if default_tunnel not in {"ngrok", "cloudflared", "cloudflared-named", "none"}:
        default_tunnel = "ngrok" if os.environ.get("NGROK_AUTHTOKEN", "").strip() else "cloudflared"

    parser = argparse.ArgumentParser(description="Launch VoiceStudio backend + tunnel (ngrok/cloudflared) on Colab.")
    parser.add_argument("--port", type=int, default=int(os.environ.get("OMNIVOICE_PORT", "3900")))
    parser.add_argument(
        "--tunnel",
        choices=["ngrok", "cloudflared", "cloudflared-named", "none"],
        default=default_tunnel,
    )
    parser.add_argument("--public-url", default=os.environ.get("VOICESTUDIO_PUBLIC_URL", ""))
    parser.add_argument("--colab-proxy-origin", default=os.environ.get("COLAB_PROXY_ORIGIN", ""))
    parser.add_argument(
        "--no-mcp-auth",
        action="store_true",
        help="Disable OMNIVOICE_MCP_REQUIRE_API_KEY (not recommended for public tunnels).",
    )
    parser.add_argument(
        "--no-accept-license",
        action="store_true",
        help="Do not automatically accept k2-fsa/OmniVoice model license on startup.",
    )
    parser.add_argument("--rotate-key", action="store_true", help="Generate a new persistent API key.")
    parser.add_argument("--daemon", action="store_true", help="Keep server & tunnel running in background.")
    args = parser.parse_args()

    conn_file = SECRETS_DIR / "runtime_connection.json"
    stop_previous_processes(conn_file, port=args.port)

    api_key = ensure_persistent_api_key(SECRETS_DIR, rotate=args.rotate_key)
    require_mcp_key = not args.no_mcp_auth

    local_url = f"http://127.0.0.1:{args.port}"
    tunnel_proc: Optional[subprocess.Popen] = None
    public_url = local_url

    def _cleanup(*_unused: object) -> None:
        if tunnel_proc and tunnel_proc.poll() is None:
            tunnel_proc.terminate()

    try:
        # 1. Start tunnel FIRST so we know the exact hostname for MCP DNS-rebinding allowlist
        if args.tunnel == "ngrok":
            print("[launcher] Opening ngrok tunnel...", flush=True)
            tunnel_proc, public_url = start_ngrok(
                args.port,
                authtoken=os.environ.get("NGROK_AUTHTOKEN"),
                domain=os.environ.get("NGROK_DOMAIN"),
                log_path=LOGS_DIR / "ngrok.log",
                daemon=args.daemon,
            )
            print(f"[launcher] ngrok URL ready: {public_url}", flush=True)
        elif args.tunnel == "cloudflared":
            print("[launcher] Opening Cloudflare Quick Tunnel (cloudflared)...", flush=True)
            tunnel_proc, public_url = start_cloudflared_quick(
                args.port,
                log_path=LOGS_DIR / "cloudflared.log",
                daemon=args.daemon,
            )
            print(f"[launcher] cloudflared URL ready: {public_url}", flush=True)
        elif args.tunnel == "cloudflared-named":
            cf_token = os.environ.get("CLOUDFLARED_TOKEN", "").strip()
            if not cf_token:
                raise RuntimeError("CLOUDFLARED_TOKEN wajib diisi untuk --tunnel cloudflared-named.")
            print("[launcher] Opening Cloudflare Named Tunnel...", flush=True)
            tunnel_proc = start_cloudflared_named(
                cf_token,
                log_path=LOGS_DIR / "cloudflared.log",
                daemon=args.daemon,
            )
            public_url = (args.public_url or "").strip().rstrip("/") or local_url

        # 2. Build VoiceStudio backend env with exact tunnel host allowlists
        env = os.environ.copy()
        env["PYTHONPATH"] = f"{REPO_DIR}:{REPO_DIR / 'backend'}"
        env["OMNIVOICE_SERVER_MODE"] = "1"
        env["OMNIVOICE_BIND_HOST"] = "127.0.0.1"
        env["OMNIVOICE_PORT"] = str(args.port)
        env["OMNIVOICE_DATA_DIR"] = str(DATA_DIR)
        env["HF_HOME"] = str(HF_HOME_DIR)
        env["HF_HUB_CACHE"] = str(HF_HOME_DIR / "hub")
        env["HF_HUB_DISABLE_XET"] = "1"
        env["OMNIVOICE_ANALYTICS_DISABLED"] = "1"
        env["OMNIVOICE_API_KEY"] = api_key
        env["OMNIVOICE_MCP_REQUIRE_API_KEY"] = "1" if require_mcp_key else "0"

        allowed_origins: list[str] = []
        mcp_allowed_hosts: list[str] = []

        if public_url.startswith("https://"):
            parsed = urlsplit(public_url)
            if parsed.hostname:
                host = parsed.hostname.lower()
                env["OMNIVOICE_PUBLIC_API_BASE"] = public_url
                allowed_origins.append(public_url)
                mcp_allowed_hosts.extend([host, f"{host}:*", f"{host}:443"])

        if args.colab_proxy_origin.strip():
            proxy_origin = args.colab_proxy_origin.strip().rstrip("/")
            if proxy_origin not in allowed_origins:
                allowed_origins.append(proxy_origin)

        if allowed_origins:
            env["OMNIVOICE_ALLOWED_ORIGINS"] = ",".join(allowed_origins)
        env["OMNIVOICE_ALLOWED_HOSTS"] = "*"
        if mcp_allowed_hosts:
            env["OMNIVOICE_MCP_ALLOWED_HOSTS"] = ",".join(dict.fromkeys(mcp_allowed_hosts))

        # 3. Start VoiceStudio FastAPI/Uvicorn server
        server_log = LOGS_DIR / "voicestudio_backend.log"
        server_log.parent.mkdir(parents=True, exist_ok=True)
        uvicorn_cmd = [
            sys.executable,
            "-m",
            "uvicorn",
            "backend.main:app",
            "--host",
            "127.0.0.1",
            "--port",
            str(args.port),
            "--workers",
            "1",
            "--proxy-headers",
            "--forwarded-allow-ips",
            "*",
        ]
        print(f"[launcher] Starting VoiceStudio backend on 127.0.0.1:{args.port} (log: {server_log})...", flush=True)
        log_fh = open(server_log, "a", encoding="utf-8")
        server_proc = subprocess.Popen(
            uvicorn_cmd,
            cwd=str(REPO_DIR),
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=log_fh,
            stderr=subprocess.STDOUT,
            start_new_session=args.daemon,
        )
        log_fh.close()

        def _cleanup_all(*_unused: object) -> None:
            _cleanup()
            if server_proc.poll() is None:
                server_proc.terminate()
                try:
                    server_proc.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    server_proc.kill()

        # 4. Wait for local /health
        health = wait_for_health(local_url, server_proc=server_proc, log_path=server_log, timeout=300.0)
        print(f"[launcher] Local backend healthy: {health}", flush=True)

        # 4b. Ensure k2-fsa/OmniVoice model licence is accepted (persisted in omnivoice_data/omnivoice.db)
        if not args.no_accept_license:
            try:
                lic = ensure_model_license_accepted(local_url, api_key, "k2-fsa/OmniVoice")
                print(
                    f"[launcher] Model licence k2-fsa/OmniVoice: {lic.get('state')} "
                    f"({lic.get('license') or 'CC-BY-NC-4.0'})",
                    flush=True,
                )
            except Exception as lic_exc:
                print(f"[launcher] Peringatan cek lisensi model: {lic_exc}", flush=True)

        # 5. Verify public tunnel + MCP Streamable HTTP endpoint
        public_check = {"health_ok": True, "mcp_ok": True, "mcp_status": 200, "mcp_detail": "local"}
        if public_url.startswith("https://"):
            public_check = verify_public_endpoints(
                public_url=public_url,
                api_key=api_key,
                require_mcp_key=require_mcp_key,
                tunnel_proc=tunnel_proc,
            )

        mcp_files = write_mcp_configs(public_url, api_key, require_mcp_key)
        conn_payload = {
            "public_url": public_url,
            "local_url": local_url,
            "mcp_url": f"{public_url}/mcp/",
            "docs_url": f"{public_url}/docs",
            "api_key": api_key,
            "require_mcp_key": require_mcp_key,
            "tunnel_provider": args.tunnel,
            "server_pid": server_proc.pid,
            "tunnel_pid": tunnel_proc.pid if tunnel_proc else None,
            "started_at": datetime.now(timezone.utc).isoformat(),
            "health": health,
            "public_check": public_check,
        }
        write_secure_json(conn_file, conn_payload)

        print_banner(
            public_url=public_url,
            local_url=local_url,
            api_key=api_key,
            tunnel_provider=args.tunnel,
            health=health,
            public_check=public_check,
            conn_file=conn_file,
            mcp_files=mcp_files,
        )

        if args.daemon:
            print("[launcher] Daemon mode aktif — server & tunnel tetap berjalan di background.", flush=True)
            return 0

        signal.signal(signal.SIGINT, lambda *_: (_cleanup_all(), sys.exit(0)))
        signal.signal(signal.SIGTERM, lambda *_: (_cleanup_all(), sys.exit(0)))
        while server_proc.poll() is None:
            time.sleep(2.0)
        return server_proc.returncode or 0

    except Exception as exc:
        print(f"[launcher] ERROR: {exc}", file=sys.stderr)
        _cleanup()
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
