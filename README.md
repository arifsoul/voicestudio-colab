# VoiceStudio Colab Launcher (Tunneling + Google Drive Persistence)

[![Open In Colab](https://colab.research.google.com/assets/colab-badge.svg)](https://colab.research.google.com/github/arifsoul/voicestudio-colab/blob/main/voicestudio_colab_launcher.ipynb)
[![License: AGPL v3](https://img.shields.io/badge/License-AGPL_v3-blue.svg)](LICENSE)

Launcher ringan untuk menjalankan [**VoiceStudio**](https://github.com/debpalash/VoiceStudio) di **Google Colab GPU** dengan penyimpanan model TTS & data permanen di **Google Drive**, persistent **`OMNIVOICE_API_KEY`** untuk akses penuh Web UI melalui tunnel publik (**`ngrok`** atau **`cloudflared`**), serta sel installer resmi untuk *sidecar engines* (**CosyVoice 3**, **VoxCPM2**, **Cohere Transcribe**, dll.).

Semua fitur **MCP (Integrations)**, manajemen profil suara, unduh model katalog, dan pengaturan dikelola **secara native dari VoiceStudio Web UI**.

## Fitur Utama

- **Clone Otomatis & Terpisah**: Meng-clone [`debpalash/VoiceStudio`](https://github.com/debpalash/VoiceStudio) ke `/content/drive/MyDrive/voicestudio-colab/VoiceStudio` tanpa memodifikasi repo upstream.
- **Model TTS Permanen di Google Drive**: Mengunduh & memverifikasi model TTS wajib **`k2-fsa/OmniVoice`** (~3 GB, 600+ bahasa termasuk Bahasa Indonesia & Inggris) ke `/content/drive/MyDrive/voicestudio-colab/hf_cache` (aman untuk Google Drive FUSE dengan `HF_HUB_DISABLE_XET=1`).
- **Web UI Tersimpan di Drive**: Build React Web UI (`frontend/dist`) dilakukan sekali di `/tmp` lalu disimpan permanen ke Drive agar sesi Colab berikutnya langsung siap pakai.
- **Persistent `OMNIVOICE_API_KEY`**: Otomatis membuat & menyimpan admin API key di `secrets/api_key.json` pada Drive (atau memakai secret `OMNIVOICE_API_KEY` dari Colab Secrets) agar seluruh halaman Web UI (`/batch/jobs`, `/profiles`, `/history`, `/ws/events`, Settings, download model, pilih engine) bebas `403` saat diakses lewat tunnel publik.
- **Pilihan Tunnel Publik (`ngrok` atau `cloudflared`)**:
  - **`ngrok`**: mendukung custom static domain (`NGROK_DOMAIN`) + `NGROK_AUTHTOKEN`.
  - **`cloudflared`**: Cloudflare Quick Tunnel (`https://*.trycloudflare.com`) tanpa akun/token (juga mendukung `cloudflared-named` via `CLOUDFLARED_TOKEN`).
- **Native VoiceStudio UI & MCP**: Meneruskan hostname tunnel ke `OMNIVOICE_PUBLIC_API_BASE` & `OMNIVOICE_MCP_ALLOWED_HOSTS` agar menu **Integrations (MCP)** native di Web UI langsung dapat digunakan.
- **Sidecar Engine Manager + Auto-Backup/Restore Archive (Cell 8 & Cell 3)**: Menampilkan status live tiap sidecar engine (`✅` Terpasang & Backup Drive, `📦` Terpasang di SSD, `💾` Backup di Drive, `⬜` Belum di-install) langsung di dropdown interaktif Cell 8. Engine dipasang di SSD lokal (`/content/voicestudio_engines`), otomatis di-backup sebagai 1 file `.tar.zst` ke `/content/drive/MyDrive/voicestudio-colab/engine_archives/`, dan otomatis di-restore di Cell 3 pada sesi Colab berikutnya.

## Struktur Direktori di Google Drive

```text
/content/drive/MyDrive/voicestudio-colab/
├── voicestudio_colab_launcher.ipynb   # Notebook launcher utama di Google Colab
├── colab/
│   ├── colab_env.py                   # Loader Colab Secrets, GitHub auth, Drive env & persistent API key
│   ├── setup_colab.py                 # Installer dependensi Python, cloudflared, zstd, Web UI & auto-restore engine
│   ├── download_models.py             # Pengunduh & verifikator model TTS k2-fsa/OmniVoice ke Drive
│   ├── engine_archives.py             # Auto-backup (.tar.zst) & auto-restore sidecar engine ke/dari Drive
│   ├── engine_ui.py                   # Widget dropdown interaktif & indikator status live sidecar engines
│   └── launch.py                      # Launcher VoiceStudio + tunnel (ngrok / cloudflared)
├── VoiceStudio/                       # (gitignored) Clone upstream debpalash/VoiceStudio
├── hf_cache/                          # (gitignored) Cache HuggingFace permanen di Drive
├── engine_archives/                   # (gitignored) Arsip .tar.zst sidecar engines (CosyVoice 3, dll.)
├── omnivoice_data/                    # (gitignored) SQLite DB, profil suara & hasil audio
├── secrets/                           # (gitignored) Persistent OMNIVOICE_API_KEY & state tunnel aktif
└── logs/                              # (gitignored) Log server, ngrok, dan cloudflared
```

## Prasyarat (Colab Secrets)

Tambahkan secret yang diperlukan di menu **Secrets** (ikon kunci di sidebar kiri Google Colab) dan aktifkan **Notebook access**:

| Secret | Wajib? | Keterangan |
|---|---|---|
| `HF_TOKEN` | Opsional (disarankan) | Token Hugging Face untuk unduhan lebih cepat & model gated |
| `NGROK_AUTHTOKEN` | Wajib jika pilih `ngrok` | Authtoken dari dashboard ngrok |
| `NGROK_DOMAIN` | Opsional (`ngrok`) | Static domain ngrok |
| `GITHUB_AUTHTOKEN` | Opsional | Token GitHub jika perlu autentikasi git |
| `GITHUB_USERNAME` | Opsional | Username GitHub untuk git credential helper |
| `OMNIVOICE_API_KEY` | Opsional | Jika tidak diisi, launcher otomatis meng-generate admin key persisten di Drive |
| `CLOUDFLARED_TOKEN` | Opsional | Hanya untuk mode `cloudflared-named` |

> Jika tidak menggunakan `ngrok`, cukup pilih `TUNNEL_PROVIDER = "cloudflared"` di Cell 2 atau Cell 5 tanpa perlu token tunnel apa pun.

## Cara Menjalankan

1. Buka [`voicestudio_colab_launcher.ipynb`](voicestudio_colab_launcher.ipynb) di Google Colab dan pilih runtime **GPU** (`Runtime -> Change runtime type -> T4 / L4 / A100 GPU`).
2. Jalankan sel secara berurutan:
   - **Cell 1**: Mount Google Drive & cek GPU.
   - **Cell 2**: Pilih `TUNNEL_PROVIDER` (`ngrok` atau `cloudflared`), muat Colab Secrets, dan clone/verifikasi repo `VoiceStudio`.
   - **Cell 3**: Install dependensi VoiceStudio, `pyngrok`, `cloudflared`, dan build Web UI (tersimpan di Drive).
   - **Cell 4**: Download & verifikasi model TTS `k2-fsa/OmniVoice` ke Google Drive.
   - **Cell 5**: Jalankan VoiceStudio + tunnel pilihan Anda (menampilkan Web UI URL & `ADMIN API KEY`).
   - **Cell 6**: Verifikasi publik `/health`, Web UI `/`, autentikasi route UI (`/batch/jobs`, `/profiles`, `/history`, `/api/settings/diagnostics`), dan native `/mcp/`.
   - **Cell 7**: Utilitas untuk cek status & API key, rotasi API key, berpindah `ngrok` <-> `cloudflared`, melihat log, atau menghentikan server.
   - **Cell 8**: *(Opsional)* Install *sidecar engine* (`cosyvoice`, `voxcpm2`, `cohere-transcribe`, dll.) secara resmi lewat `127.0.0.1` ke Google Drive.
3. Buka URL **Web UI** yang tampil pada output Cell 5, login sekali dengan **`ADMIN API KEY`**, lalu kelola suara, model, engine, dan MCP langsung dari VoiceStudio UI.

## Lisensi

Repositori ini mengikuti lisensi upstream [**VoiceStudio**](https://github.com/debpalash/VoiceStudio): **GNU Affero General Public License v3.0 (`AGPL-3.0-only`)**. Lihat [`LICENSE`](LICENSE) dan [`LICENSE-NOTICE.md`](LICENSE-NOTICE.md) untuk detail lengkap, termasuk catatan lisensi terpisah untuk bobot model yang diunduh (`k2-fsa/OmniVoice` menggunakan lisensi CC-BY-NC).
