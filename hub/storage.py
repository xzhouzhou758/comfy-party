"""Pluggable image storage backend for ComfyParty Hub.

MVP ships with LocalDiskStorage (TTL + max-bytes rolling cleanup).
Future adapters (S3 / WebDAV / NAS relay) only need to implement ImageStorage.
"""

from __future__ import annotations

import os
import time
from abc import ABC, abstractmethod
from pathlib import Path
from typing import Optional


class ImageStorage(ABC):
    @abstractmethod
    def save_image(self, filename: str, raw: bytes) -> str:
        """Persist raw image bytes and return storage key."""

    @abstractmethod
    def read_image(self, key: str) -> Optional[bytes]:
        """Read raw image bytes by storage key."""

    @abstractmethod
    def delete_image(self, key: str) -> bool:
        """Delete an image by storage key."""

    @abstractmethod
    def cleanup(self) -> dict[str, int]:
        """Run TTL / quota cleanup and return stats."""

    @abstractmethod
    def stats(self) -> dict[str, float | int | str]:
        """Return storage usage summary."""


class LocalDiskStorage(ImageStorage):
    def __init__(
        self,
        root_dir: Path,
        ttl_hours: float = 24.0,
        max_gb: float = 20.0,
    ) -> None:
        self.root_dir = Path(root_dir)
        self.root_dir.mkdir(parents=True, exist_ok=True)
        self.ttl_seconds = max(0.0, float(ttl_hours) * 3600.0)
        self.max_bytes = max(64 * 1024 * 1024, int(float(max_gb) * (1024**3)))

    def _safe_path(self, key: str) -> Optional[Path]:
        if not key or "/" in key or "\\" in key or ".." in key:
            return None
        return self.root_dir / key

    def save_image(self, filename: str, raw: bytes) -> str:
        safe = os.path.basename(filename).replace(" ", "_")
        if not safe.lower().endswith((".png", ".jpg", ".jpeg", ".webp")):
            safe += ".png"
        p = self._safe_path(safe)
        if not p:
            raise ValueError("Invalid filename")
        tmp = p.with_suffix(p.suffix + ".tmp")
        tmp.write_bytes(raw)
        tmp.replace(p)
        return safe

    def read_image(self, key: str) -> Optional[bytes]:
        p = self._safe_path(key)
        if not p or not p.is_file():
            return None
        return p.read_bytes()

    def delete_image(self, key: str) -> bool:
        p = self._safe_path(key)
        if not p or not p.is_file():
            return False
        try:
            p.unlink()
            return True
        except OSError:
            return False

    def cleanup(self) -> dict[str, int]:
        now = time.time()
        removed_ttl = 0
        removed_quota = 0
        entries: list[tuple[float, int, Path]] = []

        for p in self.root_dir.iterdir():
            if not p.is_file() or p.name.endswith(".tmp"):
                continue
            try:
                st = p.stat()
            except OSError:
                continue
            if self.ttl_seconds > 0 and (now - st.st_mtime) > self.ttl_seconds:
                try:
                    p.unlink()
                    removed_ttl += 1
                except OSError:
                    pass
            else:
                entries.append((st.st_mtime, st.st_size, p))

        total_size = sum(x[1] for x in entries)
        if total_size > self.max_bytes:
            entries.sort(key=lambda x: x[0])  # oldest first
            for _, sz, p in entries:
                if total_size <= self.max_bytes:
                    break
                try:
                    p.unlink()
                    total_size -= sz
                    removed_quota += 1
                except OSError:
                    pass

        return {"removed_ttl": removed_ttl, "removed_quota": removed_quota}

    def stats(self) -> dict[str, float | int | str]:
        count = 0
        total = 0
        for p in self.root_dir.iterdir():
            if p.is_file() and not p.name.endswith(".tmp"):
                try:
                    total += p.stat().st_size
                    count += 1
                except OSError:
                    pass
        return {
            "backend": "local_disk",
            "file_count": count,
            "used_mb": round(total / (1024 * 1024), 2),
            "max_gb": round(self.max_bytes / (1024**3), 2),
            "ttl_hours": round(self.ttl_seconds / 3600.0, 1),
        }
