import os
import re
import time
import uuid
import math
import json
import shutil
import sys
import asyncio
import subprocess
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Dict, Any, Optional

from fastapi import FastAPI, Request, Header
from fastapi.responses import JSONResponse, FileResponse, Response
from pydantic import BaseModel

# Import imageio-ffmpeg for standalone ffmpeg binary (no system ffmpeg needed)
import imageio_ffmpeg

app = FastAPI(title="YouTube VXP Converter API", docs_url=None, redoc_url=None)

CACHE_DIR = Path("/tmp/yt_vxp_cache")
CACHE_DIR.mkdir(parents=True, exist_ok=True)

SEGMENT_MS = 10000
MAX_TOTAL_BYTES = 6 * 1024 * 1024  # 6 MB phone cap
CACHE_TTL_SEC = 3600               # 60 minutes
API_TOKEN = os.environ.get("VXP_API_TOKEN", "").strip()

# Compact InnerTube proxy used by the phone for search/chart/quick-list
# requests. The handset's mobile bearer can reach Render even when direct
# TCP 443 to www.youtube.com times out, so list traffic is relayed here.
INNERTUBE_BASE = "https://www.youtube.com/youtubei/v1/"
INNERTUBE_TV_UA = (
    "Mozilla/5.0 (SMART-TV; Linux; Tizen 6.0) AppleWebKit/537.36 "
    "(KHTML, like Gecko) 76.0.3809.146/6.0 TV Safari/537.36"
)
INNERTUBE_FIELDS = {
    "search": (
        "responseContext.visitorData,contents.sectionListRenderer.contents."
        "itemSectionRenderer.contents.compactVideoRenderer("
        "videoId,title.runs.text,longBylineText.runs.text,lengthText.runs.text)"
    ),
    "browse": (
        "responseContext.visitorData,contents.sectionListRenderer.contents."
        "playlistVideoListRenderer.contents.videoRenderer("
        "videoId,title.runs.text,longBylineText.runs.text,lengthText.runs.text)"
    ),
    "next": "responseContext.visitorData",
}

# Get ffmpeg binary path from imageio-ffmpeg (pip-installed, no system ffmpeg needed)
FFMPEG_BIN = imageio_ffmpeg.get_ffmpeg_exe()
FFPROBE_BIN = "ffprobe"  # system ffprobe (imageio-ffmpeg only ships ffmpeg)

PROFILES = {
    "low": {
        "width": 160,
        "height": 120,
        "fps": 10,
        "v_bitrate": "24k",
        "v_maxrate": "24k",
        "v_bufsize": "48k",
        "v_bitrate_int": 24000,
        "a_bitrate": "12k",
        "a_bitrate_int": 12000,
        "a_channels": 1,
        "total_bitrate_est": 42000,
        "max_seg_bytes": 256 * 1024,
    },
    "mid": {
        "width": 160,
        "height": 120,
        "fps": 12,
        "v_bitrate": "40k",
        "v_maxrate": "44k",
        "v_bufsize": "88k",
        "v_bitrate_int": 40000,
        "a_bitrate": "16k",
        "a_bitrate_int": 16000,
        "a_channels": 1,
        "total_bitrate_est": 64000,
        "max_seg_bytes": 256 * 1024,
    },
    "high": {
        "width": 176,
        "height": 144,
        "fps": 15,
        "v_bitrate": "80k",
        "v_maxrate": "88k",
        "v_bufsize": "176k",
        "v_bitrate_int": 80000,
        "a_bitrate": "24k",
        "a_bitrate_int": 24000,
        "a_channels": 1,
        "total_bitrate_est": 104000,
        "max_seg_bytes": 512 * 1024,
    },
}

JOBS: Dict[str, Dict[str, Any]] = {}
VIDEO_TO_JOB: Dict[str, str] = {}

# Try these YouTube player clients in order. Datacenter IPs (Render, Fly, etc.)
# often get "Sign in to confirm you're not a bot" on the default client; other
# clients sometimes pass without cookies. "visionos" worked locally for full
# download; "tv" / "tv_simply" are TV clients that may return HLS formats.
YT_PLAYER_CLIENTS = ["visionos", "tv_simply", "tv", "web", "mweb", "web_safari", "web_embedded", "ios", "android_vr", "web_creator", ""]


def yt_player_args(client: str) -> list[str]:
    return ["--extractor-args", f"youtube:player_client={client}"] if client else []


class VideoRequest(BaseModel):
    videoId: str


def api_error(status: int, code: str, message: str) -> JSONResponse:
    return JSONResponse(
        status_code=status,
        content={"error": {"code": code, "message": message[:200]}},
        headers={"Cache-Control": "no-store"},
    )


def extract_video_id(raw: str) -> Optional[str]:
    raw = raw.strip()
    if re.fullmatch(r"[A-Za-z0-9_-]{11}", raw):
        return raw
    m = re.search(r"(?:v=|youtu\.be/|shorts/)([A-Za-z0-9_-]{11})", raw)
    return m.group(1) if m else None


def check_auth(authorization: Optional[str]) -> Optional[JSONResponse]:
    if not API_TOKEN:
        return None
    if not authorization or authorization.strip() != f"Bearer {API_TOKEN}":
        return api_error(401, "UNAUTHORIZED", "Missing or invalid Bearer token")
    return None


def forward_innertube(endpoint: str, raw_body: bytes) -> tuple[int, bytes]:
    """Relay one compact InnerTube request to YouTube from Render."""
    fields = INNERTUBE_FIELDS.get(endpoint)
    if fields is None:
        return 404, json.dumps(
            {"error": {"code": "UNKNOWN_ENDPOINT", "message": "Unsupported endpoint"}}
        ).encode("utf-8")
    query = urllib.parse.urlencode({"prettyPrint": "false", "fields": fields})
    url = f"{INNERTUBE_BASE}{endpoint}?{query}"
    req = urllib.request.Request(
        url,
        data=raw_body,
        method="POST",
        headers={
            "User-Agent": INNERTUBE_TV_UA,
            "Content-Type": "application/json",
            "Accept": "application/json",
            "Accept-Encoding": "identity",
            "X-Youtube-Client-Name": "75",
            "X-Youtube-Client-Version": "1.0",
            "Origin": "https://www.youtube.com",
            "Connection": "close",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=25) as resp:
            body = resp.read(131072)
            return getattr(resp, "status", 200), body
    except urllib.error.HTTPError as exc:
        body = exc.read(32768)
        if not body:
            body = json.dumps(
                {"error": {"code": "YOUTUBE_HTTP", "message": f"YouTube HTTP {exc.code}"}}
            ).encode("utf-8")
        return exc.code, body
    except Exception as exc:
        return 502, json.dumps(
            {
                "error": {
                    "code": "INNERTUBE_UNREACHABLE",
                    "message": str(exc)[:160],
                }
            }
        ).encode("utf-8")


def cleanup_old_jobs():
    now = time.time()
    expired = [jid for jid, j in JOBS.items() if now - j["updated_at"] > CACHE_TTL_SEC]
    for jid in expired:
        job = JOBS.pop(jid, None)
        if job:
            VIDEO_TO_JOB.pop(job["video_id"], None)
            shutil.rmtree(CACHE_DIR / j["token"], ignore_errors=True)


def run_cmd(cmd: list[str], timeout: int = 300) -> subprocess.CompletedProcess:
    return subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, timeout=timeout)


def verify_segment_ffprobe(seg_path: Path, max_bytes: int) -> bool:
    if not seg_path.exists():
        return False
    size = seg_path.stat().st_size
    if size == 0 or size > max_bytes:
        return False
    with open(seg_path, "rb") as f:
        head = f.read(65536)
    if b"ftyp3gp4" not in head[:32]:
        return False
    moov_pos = head.find(b"moov")
    mdat_pos = head.find(b"mdat")
    if moov_pos == -1 or (mdat_pos != -1 and moov_pos > mdat_pos):
        return False

    res = run_cmd([
        FFPROBE_BIN, "-v", "error", "-show_entries",
        "stream=codec_name,codec_type,width,height,sample_rate,channels",
        "-of", "json", str(seg_path)
    ], timeout=15)
    if res.returncode != 0:
        return False
    info = json.loads(res.stdout)
    streams = info.get("streams", [])
    has_v = any(s.get("codec_type") == "video" and s.get("codec_name") == "mpeg4" for s in streams)
    has_a = any(s.get("codec_type") == "audio" and s.get("codec_name") == "aac" for s in streams)
    return has_v and has_a


def process_video_job(job_id: str, base_url: str):
    job = JOBS[job_id]
    vid = job["video_id"]
    token = job["token"]
    work_dir = CACHE_DIR / token
    work_dir.mkdir(parents=True, exist_ok=True)

    try:
        job["state"] = "converting"
        job["progress"] = 5
        job["updated_at"] = time.time()

        cookies_env = os.environ.get("YT_COOKIES_B64", "").strip()
        cookie_file = work_dir / "cookies.txt"
        if cookies_env:
            import base64
            cookie_file.write_bytes(base64.b64decode(cookies_env))

        meta_res = None
        chosen_client = ""
        for client in YT_PLAYER_CLIENTS:
            meta_cmd = [
                sys.executable, "-m", "yt_dlp", "--dump-json", "--no-playlist",
                "--remote-components", "ejs:github",
            ]
            meta_cmd += yt_player_args(client)
            meta_cmd.append(f"https://www.youtube.com/watch?v={vid}")
            if cookie_file.exists():
                meta_cmd += ["--cookies", str(cookie_file)]

            meta_res = run_cmd(meta_cmd, timeout=45)
            if meta_res.returncode == 0 and meta_res.stdout.strip():
                chosen_client = client
                break
            print("yt-dlp meta failed client=%s rc=%s: %s" % (client or "default", meta_res.returncode, (meta_res.stderr or "")[-500:]), flush=True)
            low = (meta_res.stderr or "").lower()
            if any(k in low for k in ("video unavailable", "private video", "confirm your age", "age-restricted", "age restricted")):
                break

        if meta_res is None or meta_res.returncode != 0 or not meta_res.stdout.strip():
            err_txt = (meta_res.stderr if meta_res else "").lower()
            lines = [ln.strip() for ln in (meta_res.stderr if meta_res else "").splitlines() if ln.strip()]
            detail = (lines[-1] if lines else "no output")[:120]
            if "confirm your age" in err_txt or "age-restricted" in err_txt or "age restricted" in err_txt:
                job.update({"state": "error", "error_code": "AGE_RESTRICTED", "error_msg": "Age-restricted video"})
            elif "video unavailable" in err_txt or "private video" in err_txt or "unavailable" in err_txt:
                job.update({"state": "error", "error_code": "VIDEO_UNAVAILABLE", "error_msg": "Video unavailable"})
            else:
                job.update({"state": "error", "error_code": "CONVERSION_FAILED", "error_msg": "Metadata lookup failed: " + detail})
            return

        print("yt-dlp metadata ok with client=%s" % (chosen_client or "default"), flush=True)
        meta = json.loads(meta_res.stdout.splitlines()[0])
        raw_title = meta.get("title", vid)
        clean_title = re.sub(r"[^\x20-\x7E]", "", raw_title)[:80] or vid
        duration_sec = float(meta.get("duration") or 0)
        if duration_sec <= 0:
            job.update({"state": "error", "error_code": "UNSUPPORTED_VIDEO", "error_msg": "Live or zero-duration stream"})
            return

        job["progress"] = 15
        job["updated_at"] = time.time()

        src_path = work_dir / "source.%(ext)s"
        # Prefer the client that succeeded for metadata, then fall back to
        # a broad list of player clients. For each client we also try
        # multiple format selectors to avoid bot checks on high-quality formats.
        # Specific DASH format combinations that worked locally:
        dash_combos = ["133+140", "134+140", "160+140", "278+250", "242+250", "395+251"]
        # Generic selectors:
        generic_selectors = [
            "bv*[protocol=m3u8]+ba[protocol=m3u8]/bv*+ba/b",  # prefer HLS
            "bv*+ba/b",          # best video + best audio (default)
            "best[ext=mp4]/best", # prefer mp4 container
            "worst",              # lowest quality, least likely to be protected
        ]
        format_selectors = dash_combos + generic_selectors

        download_clients = []
        if chosen_client:
            download_clients.append(chosen_client)
        download_clients += ["visionos", "tv_simply", "tv", "web", "mweb", "web_safari", "web_embedded", "ios", "android_vr", "web_creator", ""]

        dl_ok_client = None
        dl_ok_format = None
        dl_files = []
        dl_res = None

        for dl_client in download_clients:
            for fmt in format_selectors:
                for old_file in work_dir.glob("source.*"):
                    try:
                        old_file.unlink()
                    except OSError:
                        pass
                dl_cmd = [
                    sys.executable, "-m", "yt_dlp", "--no-playlist",
                    "--remote-components", "ejs:github",
                    "-f", fmt,
                    "--socket-timeout", "20",
                    "--retries", "1",
                    "--fragment-retries", "1",
                    "-o", str(src_path),
                ]
                dl_cmd += yt_player_args(dl_client)
                dl_cmd.append(f"https://www.youtube.com/watch?v={vid}")
                if cookie_file.exists():
                    dl_cmd.extend(["--cookies", str(cookie_file)])
                dl_res = run_cmd(dl_cmd, timeout=120)
                dl_files = sorted(work_dir.glob("source.*"))
                if dl_res.returncode == 0 and dl_files:
                    dl_ok_client = dl_client
                    dl_ok_format = fmt
                    print(f"yt-dlp download ok with client={dl_client or 'default'} fmt={fmt}", flush=True)
                    break
                tail = (dl_res.stderr or "").replace("\n", " ")[-360:]
                print(f"yt-dlp download failed client={dl_client or 'default'} fmt={fmt} rc={dl_res.returncode}: {tail}", flush=True)
            if dl_ok_client is not None:
                break

        if dl_ok_client is None or not dl_files:
            lines = [ln.strip() for ln in ((dl_res.stderr if dl_res else "") or "").splitlines() if ln.strip()]
            detail = (lines[-1] if lines else "no output")[:120]
            job.update({"state": "error", "error_code": "CONVERSION_FAILED", "error_msg": "Source download failed: " + detail})
            return
        src_path = dl_files[0]

        job["progress"] = 35
        job["updated_at"] = time.time()

        max_low_sec = MAX_TOTAL_BYTES / (PROFILES["low"]["total_bitrate_est"] / 8.0)
        truncated = False
        effective_sec = duration_sec
        if duration_sec > max_low_sec:
            effective_sec = math.floor(max_low_sec / (SEGMENT_MS / 1000.0)) * (SEGMENT_MS / 1000.0)
            truncated = True

        duration_ms = int(round(effective_sec * 1000))
        seg_sec = SEGMENT_MS / 1000.0
        seg_count = max(1, math.ceil(duration_ms / SEGMENT_MS))

        profiles_manifest = {}

        for p_idx, (pname, pcfg) in enumerate(PROFILES.items()):
            p_dir = work_dir / pname
            p_dir.mkdir(parents=True, exist_ok=True)
            total_bytes = 0
            profile_ok = True

            for i in range(seg_count):
                start_s = i * seg_sec
                dur_s = min(seg_sec, effective_sec - start_s)
                if dur_s <= 0.1:
                    break
                seg_file = p_dir / f"{i}.3gp"
                vf = (
                    f"scale={pcfg['width']}:{pcfg['height']}:force_original_aspect_ratio=decrease,"
                    f"pad={pcfg['width']}:{pcfg['height']}:(ow-iw)/2:(oh-ih)/2"
                )
                ff_cmd = [
                    FFMPEG_BIN, "-y", "-hide_banner", "-loglevel", "error",
                    "-ss", f"{start_s:.3f}", "-t", f"{dur_s:.3f}",
                    "-i", str(src_path),
                    "-vf", vf,
                    "-r", str(pcfg["fps"]),
                    "-c:v", "mpeg4", "-profile:v", "0",
                    "-b:v", pcfg["v_bitrate"], "-maxrate", pcfg["v_maxrate"], "-bufsize", pcfg["v_bufsize"],
                    "-bf", "0", "-g", str(pcfg["fps"]), "-keyint_min", str(pcfg["fps"]), "-sc_threshold", "0",
                    "-c:a", "aac", "-profile:a", "aac_low", "-b:a", pcfg["a_bitrate"],
                    "-ar", "44100", "-ac", str(pcfg["a_channels"]),
                    "-movflags", "+faststart", "-f", "3gp", "-brand", "3gp4",
                    str(seg_file)
                ]
                ff_res = run_cmd(ff_cmd, timeout=60)
                if ff_res.returncode != 0 or not verify_segment_ffprobe(seg_file, pcfg["max_seg_bytes"]):
                    profile_ok = False
                    break

                total_bytes += seg_file.stat().st_size
                base_p = 35 + (p_idx * 30)
                job["progress"] = min(95, base_p + int(((i + 1) / seg_count) * 30))
                job["updated_at"] = time.time()

            if profile_ok:
                actual_count = len(list(p_dir.glob("*.3gp")))
                avg_bps = int((total_bytes * 8) / max(0.5, effective_sec))
                profiles_manifest[pname] = {
                    "width": pcfg["width"],
                    "height": pcfg["height"],
                    "fps": pcfg["fps"],
                    "videoCodec": "mpeg4",
                    "videoProfile": "Simple",
                    "videoBitrate": pcfg["v_bitrate_int"],
                    "audioCodec": "aac",
                    "audioProfile": "LC",
                    "audioSampleRate": 44100,
                    "audioChannels": pcfg["a_channels"],
                    "audioBitrate": pcfg["a_bitrate_int"],
                    "totalBitrate": avg_bps,
                    "segmentCount": actual_count,
                    "totalBytes": total_bytes,
                    "segmentUrlPattern": f"{base_url}/api/v1/segment/{token}/{pname}/{{index}}.3gp",
                }
            elif pname == "low":
                job.update({"state": "error", "error_code": "CONVERSION_FAILED", "error_msg": "LOW profile encode/ffprobe failed"})
                return

        src_path.unlink(missing_ok=True)
        cookie_file.unlink(missing_ok=True)

        manifest = {
            "videoId": vid,
            "title": clean_title,
            "durationMs": duration_ms,
            "segmentMs": SEGMENT_MS,
            "truncated": truncated,
            "profiles": profiles_manifest,
        }
        job["manifest"] = manifest
        job["state"] = "ready"
        job["progress"] = 100
        job["updated_at"] = time.time()

    except Exception as exc:
        job.update({"state": "error", "error_code": "CONVERSION_FAILED", "error_msg": str(exc)[:150]})


@app.get("/health")
def health():
    return {"ok": True, "version": "1"}


@app.post("/api/v1/innertube/{endpoint}")
async def innertube_proxy(
    endpoint: str,
    request: Request,
    authorization: Optional[str] = Header(None),
):
    auth_error = check_auth(authorization)
    if auth_error:
        return auth_error
    if endpoint not in INNERTUBE_FIELDS:
        return api_error(404, "UNKNOWN_ENDPOINT", "Unsupported InnerTube endpoint")
    raw = await request.body()
    if not raw or len(raw) > 4096:
        return api_error(400, "INVALID_REQUEST", "Request body must be 1..4096 bytes")
    try:
        json.loads(raw)
    except Exception:
        return api_error(400, "INVALID_JSON", "Request body must be valid JSON")
    loop = asyncio.get_running_loop()
    status, body = await loop.run_in_executor(None, forward_innertube, endpoint, raw)
    return Response(
        content=body,
        status_code=status,
        media_type="application/json",
        headers={"Cache-Control": "no-store"},
    )


@app.post("/api/v1/video")
async def start_video_post(req: VideoRequest, request: Request, authorization: Optional[str] = Header(None)):
    auth_error = check_auth(authorization)
    if auth_error:
        return auth_error
    return await handle_video_lookup(req.videoId, request)


@app.get("/api/v1/video/{video_id}")
async def start_video_get(video_id: str, request: Request, authorization: Optional[str] = Header(None)):
    auth_error = check_auth(authorization)
    if auth_error:
        return auth_error
    return await handle_video_lookup(video_id, request)


async def handle_video_lookup(raw_id: str, request: Request):
    cleanup_old_jobs()
    vid = extract_video_id(raw_id)
    if not vid:
        return api_error(400, "INVALID_VIDEO_ID", "Invalid YouTube video ID or URL")

    host = request.headers.get("x-forwarded-host") or request.headers.get("host") or ""
    base_url = f"https://{host}" if host else str(request.base_url).rstrip("/")

    existing_jid = VIDEO_TO_JOB.get(vid)
    if existing_jid and existing_jid in JOBS:
        job = JOBS[existing_jid]
        job["updated_at"] = time.time()
        if job["state"] == "ready":
            return JSONResponse(
                status_code=200,
                content={"state": "ready", "jobId": existing_jid, "progress": 100, "manifest": job["manifest"]},
            )
        if job["state"] in ("queued", "converting"):
            return JSONResponse(
                status_code=202,
                content={"state": job["state"], "jobId": existing_jid, "progress": job["progress"]},
            )

    job_id = uuid.uuid4().hex[:16]
    token = uuid.uuid4().hex
    JOBS[job_id] = {
        "job_id": job_id,
        "video_id": vid,
        "token": token,
        "state": "queued",
        "progress": 0,
        "updated_at": time.time(),
        "manifest": None,
    }
    VIDEO_TO_JOB[vid] = job_id

    loop = asyncio.get_running_loop()
    loop.run_in_executor(None, process_video_job, job_id, base_url)

    return JSONResponse(
        status_code=202,
        content={"state": "queued", "jobId": job_id, "progress": 0},
    )


@app.get("/api/v1/job/{job_id}")
def get_job(job_id: str, authorization: Optional[str] = Header(None)):
    auth_error = check_auth(authorization)
    if auth_error:
        return auth_error
    job = JOBS.get(job_id)
    if not job:
        return api_error(404, "JOB_NOT_FOUND", "Unknown or expired job ID")

    job["updated_at"] = time.time()
    if job["state"] == "ready":
        return JSONResponse(
            status_code=200,
            content={"state": "ready", "jobId": job_id, "progress": 100, "manifest": job["manifest"]},
        )
    if job["state"] == "error":
        return api_error(500, job.get("error_code", "CONVERSION_FAILED"), job.get("error_msg", "Conversion failed"))

    return JSONResponse(
        status_code=200,
        content={"state": job["state"], "jobId": job_id, "progress": job["progress"]},
    )


@app.get("/api/v1/segment/{token}/{profile}/{index}.3gp")
def get_segment(token: str, profile: str, index: int):
    if not re.fullmatch(r"[a-f0-9]{32}", token) or profile not in PROFILES or index < 0:
        return api_error(400, "INVALID_REQUEST", "Invalid segment path")

    seg_dir = CACHE_DIR / token
    if not seg_dir.exists():
        return api_error(410, "TOKEN_EXPIRED", "Segment URL expired; re-request manifest")

    seg_file = seg_dir / profile / f"{index}.3gp"
    if not seg_file.exists():
        return api_error(404, "SEGMENT_NOT_FOUND", "Segment index not found")

    size = seg_file.stat().st_size
    return FileResponse(
        path=str(seg_file),
        media_type="video/3gpp",
        headers={
            "Content-Length": str(size),
            "Cache-Control": "public, max-age=3600, no-transform",
        },
    )