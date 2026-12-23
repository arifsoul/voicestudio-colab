# VoiceStudio Colab Launcher (Tunneling + Google Drive Persistence)

[![Open In Colab](https://colab.research.google.com/assets/colab-badge.svg)](https://colab.research.google.com/github/arifsoul/voicestudio-colab/blob/main/voicestudio_colab_launcher.ipynb)
[![License: AGPL v3](https://img.shields.io/badge/License-AGPL_v3-blue.svg)](LICENSE)

Launcher ringan untuk menjalankan [**VoiceStudio**](https://github.com/debpalash/VoiceStudio) di **Google Colab GPU** dengan penyimpanan model TTS & data permanen di **Google Drive**, serta pilihan tunnel publik **`ngrok`** atau **`cloudflared`**.

Server dijalankan dengan konfigurasi Uvicorn yang sama seperti notebook resmi VoiceStudio (`examples/notebooks/OmniVoice_Studio_Colab.ipynb`), sehingga seluruh fitur **VoiceStudio Web UI** — termasuk **install model & sidecar engine (CosyVoice 3, VoxCPM2, Cohere Transcribe, dll.)**, **Settings**, dan **MCP native (Integrations)** — dapat digunakan langsung secara native dari UI tanpa perlu wrapper tambahan.

> **Catatan Keamanan**: Jangan bagikan URL tunnel publik Anda (`ngrok` / `trycloudflare.com`) ke orang yang tidak dikenal karena seluruh kontrol VoiceStudio UI dapat diakses lewat URL tersebut.

## Fitur Utama

- **Clone Otomatis & Terpisah**: Meng-clone [`debpalash/VoiceStudio`](https://github.com/debpalash/VoiceStudio) ke `/content/drive/MyDrive/voicestudio-colab/VoiceStudio` tanpa memodifikasi repo upstream.
- **Model TTS Permanen di Google Drive**: Mengunduh & memverifikasi model TTS wajib **`k2-fsa/OmniVoice`** (~3 GB, 600+ bahasa termasuk Bahasa Indonesia & Inggris) ke `/content/drive/MyDrive/voicestudio-colab/hf_cache` (aman untuk Google Drive FUSE dengan `HF_HUB_DISABLE_XET=1`).
- **Web UI Tersimpan di Drive**: Build React Web UI (`frontend/dist`) dilakukan sekali di `/tmp` lalu disimpan permanen ke Drive agar sesi Colab berikutnya langsung siap pakai.
- **PyTorch CUDA Colab Tetap Utuh**: Constraint dinamis menjaga `torch` / `torchaudio` / `torchvision` CUDA bawaan Colab tidak tertimpa.
- **Pilihan Tunnel Publik (`ngrok` atau `cloudflared`)**:
  - **`ngrok`**: mendukung custom static domain (`NGROK_DOMAIN`) + `NGROK_AUTHTOKEN`.
  - **`cloudflared`**: Cloudflare Quick Tunnel (`https://*.trycloudflare.com`) tanpa akun/token (juga mendukung `cloudflared-named` via `CLOUDFLARED_TOKEN`).
- **100% Native VoiceStudio UI**: Mendukung install model, one-click install sidecar engine (`CosyVoice 3`, `VoxCPM2`, dll.), Settings, dan native **MCP `/mcp/`** langsung dari menu **Integrations** di Web UI.

## Struktur Direktori di Google Drive

```text
/content/drive/MyDrive/voicestudio-colab/
├── voicestudio_colab_launcher.ipynb   # Notebook launcher utama di Google Colab
├── colab/
│   ├── colab_env.py                   # Loader Colab Secrets, GitHub auth & Drive persistence env
│   ├── setup_colab.py                 # Installer dependensi Python, cloudflared, cuDNN 8 & Web UI build
│   ├── download_models.py             # Pengunduh & verifikator model TTS k2-fsa/OmniVoice ke Drive
│   └── launch.py                      # Launcher VoiceStudio + tunnel (ngrok / cloudflared)
├── VoiceStudio/                       # (gitignored) Clone upstream debpalash/VoiceStudio
├── hf_cache/                          # (gitignored) Cache HuggingFace permanen di Drive
├── omnivoice_data/                    # (gitignored) SQLite DB, engine sidecar, profil suara & audio
└── logs/                              # (gitignored) Log server, ngrok, cloudflared & status tunnel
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
| `CLOUDFLARED_TOKEN` | Opsional | Hanya untuk mode `cloudflared-named` |

> Jika tidak menggunakan `ngrok`, cukup pilih `TUNNEL_PROVIDER = "cloudflared"` di Cell 2 atau Cell 5 tanpa perlu token tunnel apa pun.

## Cara Menjalankan

1. Buka [`voicestudio_colab_launcher.ipynb`](voicestudio_colab_launcher.ipynb) di Google Colab dan pilih runtime **GPU** (`Runtime -> Change runtime type -> T4 / L4 / A100 GPU`).
2. Jalankan sel secara berurutan:
   - **Cell 1**: Mount Google Drive & cek GPU.
   - **Cell 2**: Pilih `TUNNEL_PROVIDER` (`ngrok` atau `cloudflared`), muat Colab Secrets, dan clone/verifikasi repo `VoiceStudio`.
   - **Cell 3**: Install dependensi VoiceStudio, `pyngrok`, `cloudflared`, dan build Web UI (tersimpan di Drive).
   - **Cell 4**: Download & verifikasi model TTS `k2-fsa/OmniVoice` ke Google Drive.
   - **Cell 5**: Jalankan VoiceStudio + tunnel pilihan Anda.
   - **Cell 6**: Verifikasi publik `/health`, Web UI `/`, akses native UI Settings/Install, dan native `/mcp/`.
   - **Cell 7**: Utilitas untuk cek status tunnel, berpindah `ngrok` <-> `cloudflared`, melihat log, atau menghentikan server.
3. Buka URL **Web UI** yang tampil pada output Cell 5, lalu kelola model, install engine (mis. CosyVoice 3), Settings, dan MCP langsung secara native dari VoiceStudio UI.

## Lisensi

Repositori ini mengikuti lisensi upstream [**VoiceStudio**](https://github.com/debpalash/VoiceStudio): **GNU Affero General Public License v3.0 (`AGPL-3.0-only`)**. Lihat [`LICENSE`](LICENSE) dan [`LICENSE-NOTICE.md`](LICENSE-NOTICE.md) untuk detail lengkap, termasuk catatan lisensi terpisah untuk bobot model yang diunduh (`k2-fsa/OmniVoice` menggunakan lisensi CC-BY-NC).
