"""Interactive Colab widget & status helper for VoiceStudio sidecar engines."""

from __future__ import annotations

import json
import sys
import time
from pathlib import Path
from typing import Any

import httpx

COLAB_DIR = Path(__file__).resolve().parent
if str(COLAB_DIR) not in sys.path:
    sys.path.insert(0, str(COLAB_DIR))

import engine_archives
from colab_env import SECRETS_DIR

SIDECAR_CATALOG: list[tuple[str, str, str]] = [
    ("cosyvoice", "CosyVoice 3 (multilingual clone/instruct)", "TTS"),
    ("voxcpm2", "VoxCPM2 (48kHz clone/design)", "TTS"),
    ("qwen3-tts", "Qwen3-TTS Base (CUDA)", "TTS"),
    ("supertonic3", "Supertonic-3 (fast CPU ONNX)", "TTS"),
    ("pockettts", "PocketTTS (lightweight)", "TTS"),
    ("moss-tts-nano", "MOSS-TTS-Nano", "TTS"),
    ("moss-tts-v15", "MOSS-TTS-v1.5", "TTS"),
    ("indextts2", "IndexTTS 2.5", "TTS"),
    ("dots-tts", "dots.tts", "TTS"),
    ("ming-tts", "Ming-3.0-tts", "TTS"),
    ("confucius4-tts", "Confucius4-TTS", "TTS"),
    ("cohere-transcribe", "Cohere Transcribe 2 (Nano)", "ASR"),
    ("ace-music-flash", "ACE Music v1 Flash", "Music"),
    ("moss-soundeffect", "MOSS-SoundEffect v2.0", "SFX"),
]

STATE_FILE = SECRETS_DIR / "runtime_tunnel.json"


def _load_runtime() -> tuple[str, dict[str, str]]:
    if not STATE_FILE.exists():
        raise RuntimeError("Server VoiceStudio belum berjalan. Jalankan Cell 5 terlebih dahulu.")
    st = json.loads(STATE_FILE.read_text(encoding="utf-8"))
    return st["local_url"].rstrip("/"), {"Authorization": f"Bearer {st['api_key']}"}


def _archive_info(engine_id: str) -> tuple[Path | None, float]:
    for ext in (".tar.zst", ".tar.gz"):
        p = engine_archives.ARCHIVES_DIR / f"{engine_id}{ext}"
        if p.is_file():
            return p, p.stat().st_size / (1024 ** 3)
    return None, 0.0


def collect_sidecar_statuses() -> list[dict[str, Any]]:
    """Query live VoiceStudio /engines + local SSD + Drive archives for every sidecar engine."""
    live_avail: dict[str, bool] = {}
    try:
        local_url, headers = _load_runtime()
        data = httpx.get(f"{local_url}/engines", headers=headers, timeout=15.0).json()
        for blk in data.values():
            if isinstance(blk, dict) and isinstance(blk.get("backends"), list):
                for b in blk["backends"]:
                    if b.get("id"):
                        live_avail[b["id"]] = bool(b.get("available"))
    except Exception:
        pass

    rows: list[dict[str, Any]] = []
    for eid, label, category in SIDECAR_CATALOG:
        local_dir = engine_archives.ENGINES_DIR / eid
        on_ssd = local_dir.is_dir()
        avail = live_avail.get(eid, on_ssd)
        arc_path, arc_gb = _archive_info(eid)
        backed_up = arc_path is not None

        if avail and backed_up:
            icon, status_text = "✅", f"Terpasang & Backup Drive ({arc_gb:.1f} GB)"
        elif avail and not backed_up:
            icon, status_text = "📦", "Terpasang di SSD (belum backup Drive)"
        elif backed_up:
            icon, status_text = "💾", f"Backup ada di Drive ({arc_gb:.1f} GB — siap restore)"
        else:
            icon, status_text = "⬜", "Belum di-install"

        rows.append(
            {
                "id": eid,
                "label": label,
                "category": category,
                "available": avail,
                "on_ssd": on_ssd,
                "backed_up": backed_up,
                "archive_path": arc_path,
                "archive_gb": arc_gb,
                "icon": icon,
                "status_text": status_text,
                "dropdown_label": f"{icon} [{category}] {eid} — {label} ({status_text})",
            }
        )
    return rows


def print_status_table(rows: list[dict[str, Any]] | None = None) -> list[dict[str, Any]]:
    rows = rows if rows is not None else collect_sidecar_statuses()
    installed_cnt = sum(1 for r in rows if r["available"])
    backed_cnt = sum(1 for r in rows if r["backed_up"])
    print(f"Status Sidecar Engines: {installed_cnt}/{len(rows)} aktif di SSD | {backed_cnt}/{len(rows)} ter-backup di Drive")
    print("-" * 92)
    for r in rows:
        print(f"  {r['icon']} [{r['category']:5s}] {r['id']:19s} | {r['status_text']}")
    print("-" * 92)
    print("Legenda: ✅ Siap + Backup Drive | 📦 Siap di SSD | 💾 Backup di Drive | ⬜ Belum di-install", flush=True)
    return rows


def install_or_sync_engine(
    engine_id: str,
    *,
    backup_to_drive: bool = True,
    select_after: bool = False,
) -> None:
    """Install, restore from Drive archive, or backup a sidecar engine cleanly."""
    local_url, headers = _load_runtime()
    arc_path, _ = _archive_info(engine_id)
    local_dir = engine_archives.ENGINES_DIR / engine_id

    # Fast path: restore from Drive archive if missing on local SSD
    if not local_dir.is_dir() and arc_path is not None:
        engine_archives.restore_engine(arc_path, force=False)
        with httpx.Client(timeout=60.0) as client:
            r_h = client.get(f"{local_url}/engines/{engine_id}/health", headers=headers)
            print(f"[health] GET /engines/{engine_id}/health -> HTTP {r_h.status_code}: {r_h.text[:250]}", flush=True)
    else:
        with httpx.Client(timeout=30.0) as client:
            r_start = client.post(f"{local_url}/engines/sidecar/{engine_id}/install", headers=headers)
            if r_start.status_code not in (200, 202):
                raise RuntimeError(f"Gagal memulai install {engine_id}: HTTP {r_start.status_code} {r_start.text}")
            payload = r_start.json()
            print(f"[install] {engine_id}: {payload}", flush=True)

            if payload.get("status") != "already_installed":
                last_state = None
                seen_logs = 0
                while True:
                    st = client.get(
                        f"{local_url}/engines/sidecar/{engine_id}/install/status",
                        headers=headers,
                    ).json()
                    job = st.get("job") or {}
                    jstate = job.get("state")
                    logs = job.get("log") or []
                    for line in logs[seen_logs:]:
                        print(" ", line, flush=True)
                    seen_logs = len(logs)
                    if jstate != last_state:
                        steps_str = ", ".join(f"{s.get('id')}:{s.get('state')}" for s in (job.get("steps") or []))
                        print(f"[install] state={jstate} | installed={st.get('installed')} | {steps_str}", flush=True)
                        last_state = jstate
                    if st.get("installed") and jstate in (None, "done", "succeeded", "completed"):
                        print(f"\n[install] {engine_id} BERHASIL terpasang di {st.get('install_dir')}!", flush=True)
                        break
                    if jstate in ("failed", "error", "cancelled"):
                        raise RuntimeError(f"Install {engine_id} gagal: {job.get('error') or job}")
                    time.sleep(5.0)

            r_h = client.get(f"{local_url}/engines/{engine_id}/health", headers=headers, timeout=60.0)
            print(f"[health] GET /engines/{engine_id}/health -> HTTP {r_h.status_code}: {r_h.text[:250]}", flush=True)

        if backup_to_drive:
            engine_archives.backup_engine(engine_id)

    if select_after:
        with httpx.Client(timeout=30.0) as client:
            r_sel = client.post(f"{local_url}/engines/select", headers=headers, json={"engine": engine_id})
            print(f"[select] POST /engines/select ({engine_id}) -> HTTP {r_sel.status_code}: {r_sel.text[:250]}", flush=True)


def show_sidecar_manager() -> None:
    """Display live status table + interactive dropdown widget in Colab."""
    rows = print_status_table()
    try:
        import ipywidgets as widgets
        from IPython.display import display
    except Exception:
        print("\n(ipywidgets tidak tersedia — panggil engine_ui.install_or_sync_engine('<engine_id>') secara manual.)")
        return

    def _build_options(cur_rows: list[dict[str, Any]]) -> list[tuple[str, str]]:
        return [(r["dropdown_label"], r["id"]) for r in cur_rows]

    dd = widgets.Dropdown(
        options=_build_options(rows),
        description="Engine:",
        layout=widgets.Layout(width="95%"),
        style={"description_width": "60px"},
    )
    chk_backup = widgets.Checkbox(
        value=True,
        description="Auto-backup ke Drive (.tar.zst) setelah install",
        indent=False,
    )
    chk_select = widgets.Checkbox(
        value=False,
        description="Langsung pilih jadi engine aktif setelah selesai",
        indent=False,
    )
    btn_run = widgets.Button(
        description="Install / Restore / Backup Engine",
        button_style="primary",
        icon="download",
        layout=widgets.Layout(width="260px"),
    )
    btn_refresh = widgets.Button(
        description="Refresh Status",
        button_style="",
        icon="refresh",
        layout=widgets.Layout(width="150px"),
    )
    out = widgets.Output()

    def _refresh(_=None) -> None:
        selected = dd.value
        new_rows = collect_sidecar_statuses()
        dd.options = _build_options(new_rows)
        if selected in [r["id"] for r in new_rows]:
            dd.value = selected
        with out:
            out.clear_output()
            print_status_table(new_rows)

    def _on_run(_=None) -> None:
        eid = dd.value
        btn_run.disabled = True
        btn_refresh.disabled = True
        with out:
            out.clear_output()
            try:
                install_or_sync_engine(
                    eid,
                    backup_to_drive=bool(chk_backup.value),
                    select_after=bool(chk_select.value),
                )
                print("\nMemperbarui indikator dropdown ...", flush=True)
                new_rows = collect_sidecar_statuses()
                dd.options = _build_options(new_rows)
                dd.value = eid
                print_status_table(new_rows)
            except Exception as exc:
                print(f"\nERROR: {exc}", flush=True)
            finally:
                btn_run.disabled = False
                btn_refresh.disabled = False

    btn_refresh.on_click(_refresh)
    btn_run.on_click(_on_run)

    box = widgets.VBox(
        [
            dd,
            widgets.HBox([chk_backup, chk_select]),
            widgets.HBox([btn_run, btn_refresh]),
            out,
        ]
    )
    display(box)
