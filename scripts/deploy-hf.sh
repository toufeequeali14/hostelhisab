#!/usr/bin/env bash
# Deploy the committed code (HEAD) to a Hugging Face Docker Space.
#   usage:  bash scripts/deploy-hf.sh <hf-username> [space-name]
# Uploads a trimmed copy: private notes (CLAUDE.md, KICKOFF_PROMPT.md), tests and other hosts' configs stay out.
set -euo pipefail
HF_USER="${1:?usage: deploy-hf.sh <hf-username> [space-name]}"
SPACE="${2:-hostelhisab}"
ROOT="$(git rev-parse --show-toplevel)"
TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT

git -C "$ROOT" archive HEAD | tar -x -C "$TMP"
cd "$TMP"
rm -rf CLAUDE.md KICKOFF_PROMPT.md tests render.yaml docker-compose.yml scripts img*.png
# Hugging Face routes traffic to port 7860
sed -i 's/^EXPOSE 8000/ENV PORT=7860\nEXPOSE 7860/' Dockerfile
cat > README.md <<'MD'
---
title: HostelHisab
emoji: 🏠
colorFrom: green
colorTo: green
sdk: docker
app_port: 7860
pinned: false
---

# HostelHisab (demo)

Hostel fees, receipts, approvals and audit log for hostel owners. Demo data only.
MD

git init -q -b main
git lfs install --local >/dev/null
git lfs track "*.png" "*.ico" >/dev/null
git add -A
git -c user.name="$(git -C "$ROOT" config user.name)" -c user.email="$(git -C "$ROOT" config user.email)" \
    commit -q -m "Deploy $(git -C "$ROOT" rev-parse --short HEAD)"
git push -f "git@hf.co:spaces/${HF_USER}/${SPACE}" main
echo
echo "Pushed. Build logs: https://huggingface.co/spaces/${HF_USER}/${SPACE}?logs=build"
echo "App link:         https://${HF_USER}-${SPACE}.hf.space"
