# VoiceStudio Colab Launcher (Web UI + API + MCP)

[![Open In Colab](https://colab.research.google.com/assets/colab-badge.svg)](https://colab.research.google.com/github/arifsoul/voicestudio-colab/blob/main/voicestudio_colab_launcher.ipynb)
[![License: AGPL v3](https://img.shields.io/badge/License-AGPL_v3-blue.svg)](LICENSE)

Hosting [**VoiceStudio**](https://github.com/debpalash/VoiceStudio) (**Web UI + REST API + Mounted Streamable HTTP MCP `/mcp/`**) di **Google Colab GPU** dengan penyimpanan model TTS & data permanen di **Google Drive**, serta pilihan tunnel publik **`ngrok`** atau **`cloudflared`**.

## Fitur Utama

- **Clone Otomatis & Terpisah**: Meng-clone [`debpalash/VoiceStudio`](https://github.com/debpalash/VoiceStudio) ke `/content/drive/MyDrive/voicestudio-colab/VoiceStudio` sehingga mudah di-update tanpa konflik dengan skrip Colab.
- **Model TTS Permanen di Google Drive**: Mengunduh dan memverifikasi model TTS wajib **`k2-fsa/OmniVoice`** (~3 GB, 600+ bahasa termasuk Bahasa Indonesia & Inggris, zero-shot voice cloning & voice design) ke `/content/drive/MyDrive/voicestudio-colab/hf_cache` (aman untuk Google Drive FUSE dengan `HF_HUB_DISABLE_XET=1`).
- **Web UI Tersimpan di Drive**: Build React Web UI (`frontend/dist`) dijalankan di SSD lokal `/tmp` lalu disalin permanen ke Drive sehingga sesi Colab berikutnya langsung siap pakai tanpa build ulang.
- **PyTorch CUDA Colab Tetap Utuh**: Menggunakan constraint dinamis agar `torch` / `torchaudio` / `torchvision` CUDA bawaan Colab tidak tertimpa.
- **Pilihan Tunnel Publik (`ngrok` atau `cloudflared`)**:
  - **`ngrok`**: mendukung custom static domain (`NGROK_DOMAIN`) + `NGROK_AUTHTOKEN`.
  - **`cloudflared`**: Cloudflare Quick Tunnel (`https://*.trycloudflare.com`) tanpa perlu akun/token (juga mendukung `cloudflared-named` via `CLOUDFLARED_TOKEN`).
- **Siap Koneksi MCP (`/mcp/`)**: Menjalankan tunnel terlebih dahulu agar hostname persisnya langsung didaftarkan ke `OMNIVOICE_MCP_ALLOWED_HOSTS` (lolos DNS-rebinding guard MCP SDK), diamankan dengan persistent Bearer API Key (`OMNIVOICE_MCP_REQUIRE_API_KEY=1`), serta otomatis menghasilkan file konfigurasi MCP siap copy-paste.

## Struktur Direktori di Google Drive

```text
/content/drive/MyDrive/voicestudio-colab/
├── voicestudio_colab_launcher.ipynb   # Notebook launcher utama di Google Colab
├── colab/
│   ├── colab_env.py                   # Loader Colab Secrets, GitHub auth, Drive env & persistent API key
│   ├── setup_colab.py                 # Installer dependensi Python, cloudflared, cuDNN 8 & Web UI build
│   ├── download_models.py             # Pengunduh & verifikator model TTS k2-fsa/OmniVoice ke Drive
│   └── launch.py                      # Launcher server VoiceStudio + tunnel (ngrok/cloudflared) + MCP
├── VoiceStudio/                       # (gitignored) Clone upstream debpalash/VoiceStudio
├── hf_cache/                          # (gitignored) Cache HuggingFace permanen di Drive
├── omnivoice_data/                    # (gitignored) SQLite DB, profil suara, hasil audio
├── secrets/                           # (gitignored) API key persisten & config MCP runtime
└── logs/                              # (gitignored) Log server, ngrok, dan cloudflared
```

## Prasyarat (Colab Secrets)

Buka menu **Secrets** (ikon kunci di sidebar kiri Google Colab), tambahkan key berikut, dan aktifkan **Notebook access**:

| Secret | Wajib? | Keterangan |
|---|---|---|
| `HF_TOKEN` | Opsional (disarankan) | Token Hugging Face untuk unduhan lebih cepat & model gated |
| `NGROK_AUTHTOKEN` | Wajib jika pilih `ngrok` | Authtoken dari dashboard ngrok |
| `NGROK_DOMAIN` | Opsional (`ngrok`) | Static domain gratis/berbayar dari ngrok |
| `GITHUB_AUTHTOKEN` | Opsional | Token GitHub jika perlu autentikasi git |
| `GITHUB_USERNAME` | Opsional | Username GitHub untuk git credential helper |
| `CLOUDFLARED_TOKEN` | Opsional | Hanya untuk mode `cloudflared-named` |

> Jika tidak menggunakan `ngrok`, cukup pilih `TUNNEL_PROVIDER = "cloudflared"` di Cell 2 atau Cell 5 — tidak memerlukan token tunnel apa pun.

## Cara Menjalankan

1. Buka [`voicestudio_colab_launcher.ipynb`](voicestudio_colab_launcher.ipynb) di Google Colab dan pilih runtime **GPU** (`Runtime -> Change runtime type -> T4 / L4 / A100 GPU`).
2. Jalankan sel secara berurutan:
   - **Cell 1**: Mount Google Drive & cek GPU.
   - **Cell 2**: Pilih `TUNNEL_PROVIDER` (`ngrok` atau `cloudflared`), muat Colab Secrets, dan clone/verifikasi repo `VoiceStudio`.
   - **Cell 3**: Install dependensi VoiceStudio, `pyngrok`, `cloudflared`, dan build Web UI (tersimpan di Drive).
   - **Cell 4**: Download & verifikasi model TTS `k2-fsa/OmniVoice` ke Google Drive.
   - **Cell 5**: Jalankan server VoiceStudio + tunnel pilihan Anda; output menampilkan Public URL, Web UI, MCP URL, API Key, dan config MCP siap pakai.
   - **Cell 6**: Uji end-to-end `/health`, Web UI, MCP Streamable HTTP (`initialize`, `tools/list`, `check_health`, `generate_speech`) + pemutar audio inline.
   - **Cell 7**: Utilitas untuk melihat status/config MCP, berpindah tunnel (`switch_to_ngrok` / `switch_to_cloudflared`), melihat log, atau menghentikan server.

## Contoh Koneksi MCP (Streamable HTTP)

Setelah Cell 5 berjalan, salin konfigurasi dari output notebook (atau dari `secrets/mcp_http_config.json`):

```json
{
  "mcpServers": {
    "voicestudio": {
      "url": "https://<your-tunnel-domain>/mcp/",
      "headers": {
        "X-OmniVoice-Client-Id": "antigravity",
        "Authorization": "Bearer <YOUR_PERSISTENT_API_KEY>",
        "ngrok-skip-browser-warning": "true"
      }
    }
  }
}
```

> Untuk `cloudflared`, header `ngrok-skip-browser-warning` tidak diperlukan dan otomatis dihilangkan pada file config yang dihasilkan.

## Lisensi

Repositori ini mengikuti lisensi upstream [**VoiceStudio**](https://github.com/debpalash/VoiceStudio): **GNU Affero General Public License v3.0 (`AGPL-3.0-only`)**. Lihat [`LICENSE`](LICENSE) dan [`LICENSE-NOTICE.md`](LICENSE-NOTICE.md) untuk detail lengkap, termasuk catatan lisensi terpisah untuk bobot model yang diunduh (`k2-fsa/OmniVoice` menggunakan lisensi CC-BY-NC).
