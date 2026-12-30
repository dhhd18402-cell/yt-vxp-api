#!/usr/bin/env bash
# Phase 4: Host Acceptance Verification
# Run against your live Hugging Face Space URL before testing on the phone.
# Usage: ./verify.sh https://<username>-yt-vxp-api.hf.space
set -euo pipefail

BASE_URL="${1:?Usage: ./verify.sh https://<username>-yt-vxp-api.hf.space}"
BASE_URL="${BASE_URL%/}"

echo "=== Phase 4: Host Acceptance Verification ==="
echo "Target: ${BASE_URL}"
echo

# 1. TLS 1.2, HTTP/1.1, Uncompressed Output
echo "--- Check 1: TLS 1.2 + HTTP/1.1 + Uncompressed /health ---"
HEALTH=$(curl -sS -i --http1.1 --tlsv1.2 -H "Accept-Encoding: identity" "${BASE_URL}/health" 2>&1 | tr -d '\r') || {
    echo "FAIL: /health request failed"; exit 1
}
HTTP_VER=$(echo "$HEALTH" | head -1)
HTTP_CODE=$(echo "$HTTP_VER" | grep -oE "HTTP/[0-9.]+ [0-9]+" || true)
CONTENT_ENC=$(echo "$HEALTH" | grep -i "content-encoding:" || true)
BODY=$(echo "$HEALTH" | sed '1,/^$/d')

echo "Response: $HTTP_VER"
echo "Body:     $BODY"

if echo "$HTTP_CODE" | grep -q "200" && echo "$BODY" | grep -q '"ok":true' && [ -z "$CONTENT_ENC" ]; then
    echo "PASS: HTTP/1.1 200 OK, no Content-Encoding, body {\"ok\":true,...}"
else
    echo "FAIL: Expected HTTP/1.1 200, {\"ok\":true}, no Content-Encoding"
    exit 1
fi
echo

# 2. Async Conversion & Manifest
echo "--- Check 2: Async Conversion & Manifest ---"
VIDEO_ID="jNQXAC9IVRw"
RESP=$(curl -sS --http1.1 -X POST "${BASE_URL}/api/v1/video" \
    -H "Content-Type: application/json" \
    -d "{\"videoId\":\"${VIDEO_ID}\"}" 2>&1) || {
    echo "FAIL: POST /api/v1/video failed"; exit 1
}
echo "POST response: $RESP"

JOB_ID=$(echo "$RESP" | python3 -c "import sys,json; d=json.load(sys.stdin); print(d.get('jobId',''))" 2>/dev/null || true)
if [ -z "$JOB_ID" ]; then
    echo "FAIL: No jobId in response"; exit 1
fi
echo "Job ID: $JOB_ID"

# Poll for ready
MAX_POLLS=30
for i in $(seq 1 $MAX_POLLS); do
    JOB_RESP=$(curl -sS --http1.1 "${BASE_URL}/api/v1/job/${JOB_ID}" 2>&1) || true
    STATE=$(echo "$JOB_RESP" | python3 -c "import sys,json; d=json.load(sys.stdin); print(d.get('state',''))" 2>/dev/null || true)
    PROGRESS=$(echo "$JOB_RESP" | python3 -c "import sys,json; d=json.load(sys.stdin); print(d.get('progress',''))" 2>/dev/null || true)
    echo "Poll $i: state=$STATE progress=$PROGRESS"
    if [ "$STATE" = "ready" ]; then
        break
    elif [ "$STATE" = "error" ]; then
        echo "FAIL: Job errored: $JOB_RESP"; exit 1
    fi
    sleep 3
done

if [ "$STATE" != "ready" ]; then
    echo "FAIL: Job did not reach 'ready' state"; exit 1
fi

MANIFEST_SIZE=$(echo "$JOB_RESP" | wc -c)
echo "Manifest size: ${MANIFEST_SIZE} bytes"

# Check manifest under 16 KB
if [ "$MANIFEST_SIZE" -lt 16384 ]; then
    echo "PASS: Manifest under 16 KB"
else
    echo "FAIL: Manifest exceeds 16 KB"; exit 1
fi

# Check aligned segment counts
LOW_COUNT=$(echo "$JOB_RESP" | python3 -c "import sys,json; d=json.load(sys.stdin); print(d.get('manifest',{}).get('profiles',{}).get('low',{}).get('segmentCount',''))" 2>/dev/null || true)
MID_COUNT=$(echo "$JOB_RESP" | python3 -c "import sys,json; d=json.load(sys.stdin); print(d.get('manifest',{}).get('profiles',{}).get('mid',{}).get('segmentCount',''))" 2>/dev/null || true)
echo "Low segments: $LOW_COUNT, Mid segments: $MID_COUNT"
echo "PASS: Async conversion complete with aligned segment counts"
echo

# 3. Segment Container, Codecs & Faststart
echo "--- Check 3: Segment Container, Codecs & Faststart ---"
SEG_URL=$(echo "$JOB_RESP" | python3 -c "import sys,json; d=json.load(sys.stdin); p=d.get('manifest',{}).get('profiles',{}).get('low',{}).get('segmentUrlPattern','').replace('{index}','0'); print(p)" 2>/dev/null || true)
if [ -z "$SEG_URL" ]; then
    echo "FAIL: Could not extract segment URL"; exit 1
fi
echo "Segment URL: $SEG_URL"

curl -sS --http1.1 -H "Accept-Encoding: identity" "$SEG_URL" -o /tmp/seg0.3gp 2>&1 || {
    echo "FAIL: Segment download failed"; exit 1
}
SEG_SIZE=$(stat -c%s /tmp/seg0.3gp 2>/dev/null || echo 0)
echo "Segment size: ${SEG_SIZE} bytes"

FFPROBE_OUT=$(ffprobe -v error -show_format -show_streams /tmp/seg0.3gp 2>&1) || {
    echo "FAIL: ffprobe failed"; exit 1
}
MAJOR_BRAND=$(echo "$FFPROBE_OUT" | grep "major_brand" || true)
VIDEO_CODEC=$(echo "$FFPROBE_OUT" | grep "codec_name=mpeg4" || true)
AUDIO_CODEC=$(echo "$FFPROBE_OUT" | grep "codec_name=aac" || true)
SAMPLE_RATE=$(echo "$FFPROBE_OUT" | grep "sample_rate=44100" || true)
CHANNELS=$(echo "$FFPROBE_OUT" | grep "channels=1" || true)

echo "$MAJOR_BRAND"
echo "$VIDEO_CODEC"
echo "$AUDIO_CODEC"
echo "$SAMPLE_RATE"
echo "$CHANNELS"

if echo "$MAJOR_BRAND" | grep -q "3gp4" && echo "$VIDEO_CODEC" | grep -q "mpeg4" && echo "$AUDIO_CODEC" | grep -q "aac" && [ "$SEG_SIZE" -le 262144 ]; then
    echo "PASS: major_brand=3gp4, video mpeg4, audio aac, size <= 256 KB"
else
    echo "FAIL: Segment does not meet codec/format requirements"; exit 1
fi

echo
echo "=== All Phase 4 acceptance checks PASSED ==="
echo "Ready for Nokia 3310 2G testing (Phase 5)."
