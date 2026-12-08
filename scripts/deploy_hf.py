"""Create/update the Hugging Face Docker Space and upload the committed app (HEAD).

    uv run --with huggingface_hub python scripts/deploy_hf.py <hf-username> [space-name]

Reads the HF token from ~/.cache/huggingface/token (never printed). Uploads a trimmed copy of HEAD:
private notes (CLAUDE.md, KICKOFF_PROMPT.md), tests and other hosts' configs stay out.
Optional: SECRET_KEY_FILE=<path> sets the Space secret SECRET_KEY from that file.
"""

import io
import os
import subprocess
import sys
import tarfile
import tempfile
from pathlib import Path

from huggingface_hub import HfApi

SKIP = ("CLAUDE.md", "KICKOFF_PROMPT.md", "tests/", "render.yaml", "docker-compose.yml", "scripts/")
README = """---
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
"""


def main() -> None:
    user = sys.argv[1]
    space = sys.argv[2] if len(sys.argv) > 2 else "hostelhisab"
    repo_id = f"{user}/{space}"
    api = HfApi()
    who = api.whoami()["name"]
    print(f"Logged in to Hugging Face as: {who}")

    api.create_repo(repo_id, repo_type="space", space_sdk="docker", private=False, exist_ok=True)
    secret_file = os.environ.get("SECRET_KEY_FILE")
    if secret_file:
        api.add_space_secret(repo_id, "SECRET_KEY", Path(secret_file).read_text().strip())
    api.add_space_variable(repo_id, "SESSION_HTTPS_ONLY", "true")

    root = subprocess.run(["git", "rev-parse", "--show-toplevel"], capture_output=True, text=True,
                          check=True).stdout.strip()
    sha = subprocess.run(["git", "rev-parse", "--short", "HEAD"], capture_output=True, text=True, cwd=root,
                         check=True).stdout.strip()
    archive = subprocess.run(["git", "archive", "HEAD"], capture_output=True, cwd=root, check=True).stdout
    with tempfile.TemporaryDirectory() as tmp:
        with tarfile.open(fileobj=io.BytesIO(archive)) as tar:
            tar.extractall(tmp, members=[m for m in tar.getmembers() if not m.name.startswith(SKIP)],
                           filter="data")
        d = Path(tmp)
        df = d / "Dockerfile"
        df.write_text(df.read_text().replace("EXPOSE 8000", "ENV PORT=7860\nEXPOSE 7860"), newline="\n")
        (d / "README.md").write_text(README, encoding="utf-8", newline="\n")
        api.upload_folder(repo_id=repo_id, repo_type="space", folder_path=tmp,
                          commit_message=f"Deploy {sha}", delete_patterns=["*"])
    print(f"Uploaded {sha}.")
    print(f"Build logs: https://huggingface.co/spaces/{repo_id}?logs=build")
    print(f"App link:   https://{user}-{space}.hf.space".lower())


if __name__ == "__main__":
    main()
