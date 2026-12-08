"""File storage behind a tiny interface so S3 can be swapped in later.

Uploaded files are NOT served as public static files (CNIC/photos are sensitive);
they are streamed through an authenticated route that checks access first.
"""

import secrets
from pathlib import Path
from typing import Protocol

from fastapi import UploadFile

from app.config import get_settings

ALLOWED_EXT = {".jpg", ".jpeg", ".png", ".webp", ".heic", ".pdf"}
MAX_BYTES = 8 * 1024 * 1024


class Storage(Protocol):
    def save(self, upload: UploadFile, folder: str) -> str: ...
    def path(self, key: str) -> Path: ...


class LocalStorage:
    def __init__(self, root: Path):
        self.root = root
        self.root.mkdir(parents=True, exist_ok=True)

    def save(self, upload: UploadFile, folder: str) -> str:
        ext = Path(upload.filename or "").suffix.lower()
        if ext not in ALLOWED_EXT:
            raise ValueError("Unsupported file type")
        data = upload.file.read(MAX_BYTES + 1)
        if len(data) > MAX_BYTES:
            raise ValueError("File too large (max 8 MB)")
        key = f"{folder}/{secrets.token_urlsafe(16)}{ext}"
        dest = self.root / key
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(data)
        return key

    def path(self, key: str) -> Path:
        p = (self.root / key).resolve()
        if not p.is_relative_to(self.root.resolve()):
            raise ValueError("Invalid key")
        return p


storage: Storage = LocalStorage(get_settings().upload_dir)
