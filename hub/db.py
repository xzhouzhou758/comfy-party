"""SQLite WAL persistence for ComfyParty Hub.

Stores:
  - worker_keys : Contributor credentials bound to user_id + node nickname
  - gallery     : Generated image metadata (with visibility & contributor stats)
  - favorites   : Reusable prompt presets
"""

from __future__ import annotations

import hashlib
import json
import secrets
import sqlite3
import time
from pathlib import Path
from typing import Any, Optional


DEFAULT_FAVORITES = [
    {
        "id": "preset-kyoto-sunset",
        "title": "京都湖畔夕阳 · 米白蕾丝裙",
        "recipe_id": "moss_2d",
        "style": "二次元2.5D",
        "idea": "夕阳下的京都湖畔木亭，长发单侧麻花辫御姐穿米白蕾丝吊带裙和针织开衫，枫叶斑驳木漏日",
        "prompt": "2.5D半厚涂二次元插画质感，中景平视构图，黄金时刻暖金色斜阳透过茂密枫叶洒下斑驳木漏日。一位修长优雅的东亚年轻女性，留着光泽深棕色长发并在单侧松散编起麻花辫，空气刘海轻拂额头，琥珀色眼眸通透温柔，面带安静微笑望向镜头。她身着飘逸的米白色亚麻蕾丝吊带连衣裙，外搭微露香肩的轻薄奶油色针织开衫，轻倚京都湖畔古朴木亭栏杆。温暖轮廓光照亮发丝、锁骨与布料褶皱，背景湖面泛起翡翠色波光、青苔石灯笼与远山薄雾，浅景深电影级光影层次。",
    },
    {
        "id": "preset-cafe-film",
        "title": "午后咖啡馆 · 胶片自然光人像",
        "recipe_id": "krea2",
        "style": "写实胶片",
        "idea": "午后阳光斜射的木质咖啡馆，东亚女生托腮微笑，35mm胶片自然光人像",
        "prompt": "Candid 35mm film portrait photograph inside a cozy wooden cafe during late afternoon golden hour. A natural-looking 22-year-old East Asian woman with shoulder-length glossy black hair and soft wispy bangs sits by a sunlit window at a round oak table, gently resting her chin on one hand with a warm relaxed smile looking toward the camera. She wears an oatmeal ribbed knit sweater with sleeves slightly pushed up. Warm diagonal sunlight through glass illuminates fine skin texture, hair strands, and a ceramic latte cup beside an open notebook. Shallow depth of field, authentic film grain, soft warm highlights and rich natural shadows.",
    },
    {
        "id": "preset-cyber-rain",
        "title": "霓虹雨夜天桥 · 赛博氛围",
        "recipe_id": "z_image",
        "style": "清透日系",
        "idea": "霓虹雨夜东京天桥，撑透明雨伞的短发少女回眸，青蓝与洋红霓虹倒影",
        "prompt": "Cinematic night street photography on a rain-slicked Tokyo pedestrian overpass, medium shot from slightly behind as a stylish young East Asian woman with a sleek dark bob haircut turns back toward the camera with a calm enigmatic gaze. She holds a clear vinyl umbrella beaded with glowing raindrops and wears an oversized charcoal trench coat over a white turtleneck. Vivid cyan and magenta neon signage reflects across wet asphalt and mist in the background, crisp rim light outlining her umbrella and coat shoulders, shallow depth of field with luminous bokeh.",
    },
]


class HubDB:
    def __init__(self, db_path: Path) -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(str(self.db_path), check_same_thread=False)
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA journal_mode=WAL")
        self.conn.execute("PRAGMA synchronous=NORMAL")
        self._init_schema()

    def _init_schema(self) -> None:
        self.conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS worker_keys (
                id TEXT PRIMARY KEY,
                owner_id TEXT NOT NULL,
                owner_name TEXT NOT NULL,
                label TEXT NOT NULL,
                key_hash TEXT NOT NULL UNIQUE,
                key_prefix TEXT NOT NULL,
                created_at INTEGER NOT NULL,
                last_seen_at INTEGER DEFAULT 0,
                jobs_completed INTEGER DEFAULT 0,
                revoked INTEGER DEFAULT 0
            );

            CREATE TABLE IF NOT EXISTS gallery (
                id TEXT PRIMARY KEY,
                filename TEXT NOT NULL UNIQUE,
                user_id TEXT NOT NULL,
                username TEXT NOT NULL,
                worker_id TEXT NOT NULL,
                worker_name TEXT NOT NULL,
                recipe_id TEXT NOT NULL,
                recipe_name TEXT NOT NULL,
                model_name TEXT NOT NULL,
                prompt TEXT NOT NULL,
                negative TEXT DEFAULT '',
                width INTEGER NOT NULL,
                height INTEGER NOT NULL,
                steps INTEGER NOT NULL,
                seed INTEGER NOT NULL,
                elapsed_sec REAL DEFAULT 0,
                is_public INTEGER DEFAULT 1,
                created_at INTEGER NOT NULL
            );

            CREATE TABLE IF NOT EXISTS favorites (
                id TEXT PRIMARY KEY,
                user_id TEXT NOT NULL,
                title TEXT NOT NULL,
                recipe_id TEXT DEFAULT '',
                style TEXT DEFAULT '',
                idea TEXT DEFAULT '',
                prompt TEXT NOT NULL,
                created_at INTEGER NOT NULL
            );
            """
        )
        self.conn.commit()
        cur = self.conn.execute("SELECT COUNT(*) FROM favorites")
        if cur.fetchone()[0] == 0:
            now = int(time.time())
            for item in DEFAULT_FAVORITES:
                self.conn.execute(
                    "INSERT OR IGNORE INTO favorites (id, user_id, title, recipe_id, style, idea, prompt, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                    (
                        item["id"],
                        "system",
                        item["title"],
                        item["recipe_id"],
                        item["style"],
                        item["idea"],
                        item["prompt"],
                        now,
                    ),
                )
            self.conn.commit()

    def close(self) -> None:
        self.conn.close()

    @staticmethod
    def hash_key(raw_key: str) -> str:
        return hashlib.sha256(raw_key.encode("utf-8")).hexdigest()

    def create_worker_key(self, owner_id: str, owner_name: str, label: str) -> dict[str, Any]:
        raw_key = "cpw_" + secrets.token_urlsafe(24)
        kid = "wk_" + secrets.token_hex(6)
        kh = self.hash_key(raw_key)
        now = int(time.time())
        clean_label = (label or "我的算力节点").strip()[:40]
        self.conn.execute(
            "INSERT INTO worker_keys (id, owner_id, owner_name, label, key_hash, key_prefix, created_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (kid, owner_id, owner_name, clean_label, kh, raw_key[:12] + "…", now),
        )
        self.conn.commit()
        return {
            "id": kid,
            "label": clean_label,
            "key": raw_key,
            "key_prefix": raw_key[:12] + "…",
            "created_at": now,
        }

    def verify_worker_key(self, raw_key: str) -> Optional[dict[str, Any]]:
        if not raw_key:
            return None
        kh = self.hash_key(raw_key.strip())
        row = self.conn.execute(
            "SELECT * FROM worker_keys WHERE key_hash = ? AND revoked = 0", (kh,)
        ).fetchone()
        if not row:
            return None
        self.conn.execute(
            "UPDATE worker_keys SET last_seen_at = ? WHERE id = ?", (int(time.time()), row["id"])
        )
        self.conn.commit()
        return dict(row)

    def list_worker_keys(self, owner_id: str, is_admin: bool = False) -> list[dict[str, Any]]:
        if is_admin:
            rows = self.conn.execute(
                "SELECT id, owner_id, owner_name, label, key_prefix, created_at, last_seen_at, jobs_completed, revoked FROM worker_keys ORDER BY created_at DESC"
            ).fetchall()
        else:
            rows = self.conn.execute(
                "SELECT id, owner_id, owner_name, label, key_prefix, created_at, last_seen_at, jobs_completed, revoked FROM worker_keys WHERE owner_id = ? ORDER BY created_at DESC",
                (owner_id,),
            ).fetchall()
        return [dict(r) for r in rows]

    def revoke_worker_key(self, key_id: str, owner_id: str, is_admin: bool = False) -> bool:
        if is_admin:
            cur = self.conn.execute("UPDATE worker_keys SET revoked = 1 WHERE id = ?", (key_id,))
        else:
            cur = self.conn.execute(
                "UPDATE worker_keys SET revoked = 1 WHERE id = ? AND owner_id = ?", (key_id, owner_id)
            )
        self.conn.commit()
        return cur.rowcount > 0

    def increment_worker_jobs(self, key_id: str) -> None:
        if not key_id:
            return
        self.conn.execute(
            "UPDATE worker_keys SET jobs_completed = jobs_completed + 1, last_seen_at = ? WHERE id = ?",
            (int(time.time()), key_id),
        )
        self.conn.commit()

    def add_gallery_item(self, item: dict[str, Any]) -> None:
        self.conn.execute(
            """
            INSERT OR REPLACE INTO gallery
            (id, filename, user_id, username, worker_id, worker_name, recipe_id, recipe_name, model_name,
             prompt, negative, width, height, steps, seed, elapsed_sec, is_public, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                item["id"],
                item["filename"],
                item["user_id"],
                item["username"],
                item["worker_id"],
                item["worker_name"],
                item["recipe_id"],
                item["recipe_name"],
                item["model_name"],
                item["prompt"],
                item.get("negative", ""),
                int(item["width"]),
                int(item["height"]),
                int(item["steps"]),
                int(item["seed"]),
                float(item.get("elapsed_sec", 0.0)),
                1 if item.get("is_public", True) else 0,
                int(item.get("created_at", time.time())),
            ),
        )
        self.conn.commit()

    def list_gallery(
        self,
        viewer_id: str,
        scope: str = "all",
        limit: int = 60,
        existing_filenames: Optional[set[str]] = None,
    ) -> list[dict[str, Any]]:
        if scope == "mine":
            rows = self.conn.execute(
                "SELECT * FROM gallery WHERE user_id = ? ORDER BY created_at DESC LIMIT ?",
                (viewer_id, limit),
            ).fetchall()
        else:
            rows = self.conn.execute(
                "SELECT * FROM gallery WHERE is_public = 1 OR user_id = ? ORDER BY created_at DESC LIMIT ?",
                (viewer_id, limit),
            ).fetchall()
        out = []
        for r in rows:
            d = dict(r)
            if existing_filenames is not None and d["filename"] not in existing_filenames:
                continue
            out.append(d)
        return out

    def get_gallery_by_filename(self, filename: str) -> Optional[dict[str, Any]]:
        row = self.conn.execute("SELECT * FROM gallery WHERE filename = ?", (filename,)).fetchone()
        return dict(row) if row else None

    def delete_gallery_item(self, filename: str, user_id: str, is_admin: bool = False) -> bool:
        if is_admin:
            cur = self.conn.execute("DELETE FROM gallery WHERE filename = ?", (filename,))
        else:
            cur = self.conn.execute(
                "DELETE FROM gallery WHERE filename = ? AND user_id = ?", (filename, user_id)
            )
        self.conn.commit()
        return cur.rowcount > 0

    def prune_missing_gallery(self, existing_filenames: set[str]) -> int:
        rows = self.conn.execute("SELECT filename FROM gallery").fetchall()
        gone = [r["filename"] for r in rows if r["filename"] not in existing_filenames]
        if gone:
            self.conn.executemany("DELETE FROM gallery WHERE filename = ?", [(f,) for f in gone])
            self.conn.commit()
        return len(gone)

    def list_favorites(self, user_id: str) -> list[dict[str, Any]]:
        rows = self.conn.execute(
            "SELECT * FROM favorites WHERE user_id IN ('system', ?) ORDER BY created_at DESC LIMIT 100",
            (user_id,),
        ).fetchall()
        return [dict(r) for r in rows]

    def add_favorite(self, user_id: str, data: dict[str, Any]) -> dict[str, Any]:
        fid = "fav_" + secrets.token_hex(6)
        now = int(time.time())
        item = {
            "id": fid,
            "user_id": user_id,
            "title": (data.get("title") or "未命名模板").strip()[:60],
            "recipe_id": (data.get("recipe_id") or "").strip()[:40],
            "style": (data.get("style") or "二次元2.5D").strip()[:40],
            "idea": (data.get("idea") or "").strip()[:800],
            "prompt": (data.get("prompt") or "").strip()[:4000],
            "created_at": now,
        }
        self.conn.execute(
            "INSERT INTO favorites (id, user_id, title, recipe_id, style, idea, prompt, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (
                item["id"],
                item["user_id"],
                item["title"],
                item["recipe_id"],
                item["style"],
                item["idea"],
                item["prompt"],
                item["created_at"],
            ),
        )
        self.conn.commit()
        return item

    def delete_favorite(self, fav_id: str, user_id: str, is_admin: bool = False) -> bool:
        if is_admin:
            cur = self.conn.execute("DELETE FROM favorites WHERE id = ?", (fav_id,))
        else:
            cur = self.conn.execute(
                "DELETE FROM favorites WHERE id = ? AND user_id = ?", (fav_id, user_id)
            )
        self.conn.commit()
        return cur.rowcount > 0
