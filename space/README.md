---
title: YouTube VXP Converter Demo
emoji: 📱
colorFrom: blue
colorTo: indigo
sdk: static
app_file: index.html
pinned: false
license: mit
---

# YouTube VXP Converter Demo

A static frontend demo for the **YouTube VXP Converter & Segment API**. Converts YouTube videos into **3gp4 (MPEG-4 Simple Profile + AAC-LC)** segments for the Nokia 3310 2G (MT6260A / MRE + BearSSL).

## What this demo does

- Accepts a YouTube video ID or URL
- Calls your deployed YouTube VXP Converter API to start an async conversion job
- Polls until the job is ready
- Displays the manifest with `low` and `mid` profile segment URL patterns

## Setup

### 1. Deploy the API backend

Deploy the API from `/home/dhiraj/yt-vxp-api/` to a host (e.g. your Ubuntu machine with Cloudflare Tunnel, or any VPS):

```
cd /home/dhiraj/yt-vxp-api
python3 -m uvicorn app:app --host 0.0.0.0 --port 7860 --http h11
```

### 2. Configure this Space

Open this Space in your browser. On first load, you'll be prompted to enter your API base URL (e.g. `https://your-username-yt-vxp-api.hf.space` or `https://your-trycloudflare.com`). It will be saved in your browser's localStorage.

Optionally set `VXP_API_TOKEN` in localStorage if your API is protected.

## Profiles

| Profile | Resolution | FPS | Video | Audio | Max Segment |
|---------|-----------|-----|-------|-------|-------------|
| low | 160×120 | 10 | MPEG-4 SP 24 kbps | AAC-LC 12 kbps mono | 256 KB |
| mid | 160×120 | 12 | MPEG-4 SP 40 kbps | AAC-LC 16 kbps mono | 256 KB |

Total download capped at 6 MB; long videos are truncated to fit.

## Nokia 3310 2G Integration

Set `server=https://your-api-base-url` in the phone's `YOUTUBE.CFG`. Always send `Accept-Encoding: identity` and `Connection: close`. Free HF Spaces sleep after 48h of inactivity (~20–30s wake); keep your VXP JSON timeout at 45s.
