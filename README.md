# YouTube VXP Converter & Segment API

Standalone FastAPI service that converts YouTube videos into 10-second **3gp4 (MPEG-4 Simple Profile + AAC-LC)** segments for the Nokia 3310 2G (MT6260A / MRE + BearSSL). Designed to deploy free on **Hugging Face Spaces** (Docker SDK, no credit card).

## Project

```
yt-vxp-api/
├── Dockerfile          # Python 3.11-slim + ffmpeg + ca-certificates
├── requirements.txt    # fastapi, uvicorn, yt-dlp
├── app.py              # FastAPI application (async job queue + segment serving)
├── deploy.sh           # Hugging Face Spaces deployment helper
├── verify.sh           # Phase 4 acceptance verification
└── .gitignore
```

## API Endpoints

| Endpoint | Method | Description |
|----------|--------|-------------|
| `/health` | GET | Health check: `{"ok": true, "version": "1"}` |
| `/api/v1/innertube/{search\|browse\|next}` | POST | Compact InnerTube proxy (YouTube search/chart/visitor); forwards the TVHTML5_SIMPLY JSON body to YouTube from Render |
| `/api/v1/video` | POST | Start conversion (body: `{"videoId": "..."}`) |
| `/api/v1/video/{id}` | GET | Start conversion by video ID in path |
| `/api/v1/job/{id}` | GET | Job status / manifest |
| `/api/v1/segment/{token}/{profile}/{index}.3gp` | GET | Serve a 10-second video segment |

## Profiles

| Profile | Resolution | FPS | Video | Audio | Max Seg |
|---------|-----------|-----|-------|-------|---------|
| `low` | 160×120 | 10 | MPEG-4 SP 24 kbps | AAC-LC 12 kbps mono | 256 KB |
| `mid` | 160×120 | 12 | MPEG-4 SP 40 kbps | AAC-LC 16 kbps mono | 256 KB |
| `high` | 176×144 | 15 | MPEG-4 SP 80 kbps | AAC-LC 24 kbps mono | 512 KB |

Total download capped at 6 MB; long videos are truncated to fit.

## Authentication

Optional Bearer token via `VXP_API_TOKEN` environment variable. When set, all endpoints except `/health` require `Authorization: Bearer <token>`.

## Deploy on Hugging Face Spaces (Phase 2–3)

```bash
# 1. Create a new Docker Space at https://huggingface.co/new-space
#    - SDK: Docker
#    - Hardware: CPU basic (free)
#    - Visibility: Public

# 2. Deploy this project
cd /home/dhiraj/yt-vxp-api
./deploy.sh <your-hf-username>

# 3. Add optional secrets in Space Settings → Variables and secrets:
#    - VXP_API_TOKEN   (protect the endpoint)
#    - YT_COOKIES_B64  (base64-encoded cookies.txt to bypass bot blocks)
```

## Local Verification (Phase 4)

```bash
./verify.sh https://<your-hf-username>-yt-vxp-api.hf.space
```

## Nokia 3310 2G Integration (Phase 5)

Set the base URL in the phone's `YOUTUBE.CFG`:
```
server=https://<your-hf-username>-yt-vxp-api.hf.space
```

Always send `Accept-Encoding: identity` and `Connection: close`. Free HF Spaces cold-start after 48h of inactivity (~20–30s wake); keep the VXP JSON timeout at 45s.
