#!/usr/bin/env bash
# Deploy the YouTube VXP Converter API to Hugging Face Spaces.
# Usage: ./deploy.sh <hf-username> [space-name]
set -euo pipefail

USERNAME="${1:?Usage: ./deploy.sh <hf-username> [space-name]}"
SPACE_NAME="${2:-yt-vxp-api}"
REMOTE="https://huggingface.co/spaces/${USERNAME}/${SPACE_NAME}"

echo "=== YouTube VXP Converter API - HF Spaces Deploy ==="
echo "Username: ${USERNAME}"
echo "Space:    ${SPACE_NAME}"
echo "Remote:   ${REMOTE}"
echo

# Check for git
if ! command -v git >/dev/null 2>&1; then
    echo "ERROR: git is required. Install it and re-run." >&2
    exit 1
fi

# Check for huggingface-cli
if ! command -v huggingface-cli >/dev/null 2>&1; then
    echo "NOTE: huggingface-cli not found. Install with: pip install huggingface_hub"
    echo "Then run: huggingface-cli login"
    echo
fi

# Create a temporary git repo for the Space
TMPDIR=$(mktemp -d)
trap 'rm -rf "$TMPDIR"' EXIT

cp Dockerfile requirements.txt app.py "$TMPDIR/"
cd "$TMPDIR"
git init
git add -A
git -c user.email="deploy@local" -c user.name="deploy" commit -m "Initial deploy of yt-vxp-api" >/dev/null 2>&1 || true

echo "Pushing to ${REMOTE} ..."
if command -v huggingface-cli >/dev/null 2>&1; then
    huggingface-cli create-repo --type space "${USERNAME}/${SPACE_NAME}" 2>/dev/null || true
    git remote add origin "${REMOTE}.git"
    git push -u origin main 2>&1 || {
        echo "Push failed. You may need to:"
        echo "  1. Create the Space manually at https://huggingface.co/new-space"
        echo "  2. Set SDK: Docker, Hardware: CPU basic, Visibility: Public"
        echo "  3. Then push: git remote add origin ${REMOTE}.git && git push -u origin main"
    }
else
    echo "Manual steps required:"
    echo "  1. Create Space at https://huggingface.co/new-space (Docker, CPU basic, Public)"
    echo "  2. Clone it: git clone ${REMOTE}.git"
    echo "  3. Copy Dockerfile, requirements.txt, app.py into it"
    echo "  4. Commit and push"
fi

echo
echo "Done. Wait ~2-3 minutes for the Space to build, then run:"
echo "  ./verify.sh https://${USERNAME}-${SPACE_NAME}.hf.space"
