"""Pluggable authentication layer for ComfyParty Hub.

Supported modes (COMFYPARTY_AUTH_MODE):
  - none          : Open access / local dev mode (no login required).
  - token         : Built-in invite passphrase login with signed HttpOnly cookie.
  - proxy_header  : Trust upstream reverse-proxy headers (e.g. Nginx auth_request),
                    optionally guarded by COMFYPARTY_PROXY_SECRET.
  - remote_cookie : Verify incoming browser Cookie against an upstream portal endpoint
                    (e.g. agy-pot /api/me) with short TTL caching.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import secrets
import time
from dataclasses import dataclass
from typing import Any, Optional

import aiohttp
from aiohttp import web


@dataclass
class AuthUser:
    user_id: str
    username: str
    role: str = "member"  # "admin" | "member" | "guest"
    avatar: str = ""
    auth_via: str = "none"

    @property
    def is_admin(self) -> bool:
        return self.role == "admin"

    def to_dict(self) -> dict[str, Any]:
        return {
            "user_id": self.user_id,
            "username": self.username,
            "role": self.role,
            "is_admin": self.is_admin,
            "avatar": self.avatar,
            "auth_via": self.auth_via,
        }


def _extract_dotted(data: Any, dotted: str) -> Any:
    cur = data
    for part in dotted.split("."):
        if not part:
            continue
        if isinstance(cur, dict) and part in cur:
            cur = cur[part]
        else:
            return None
    return cur


class AuthManager:
    def __init__(self) -> None:
        self.mode = os.environ.get("COMFYPARTY_AUTH_MODE", "none").strip().lower()
        self.secret = os.environ.get("COMFYPARTY_SESSION_SECRET") or secrets.token_hex(32)
        self.invite_token = os.environ.get("COMFYPARTY_INVITE_TOKEN", "").strip()
        self.admin_token = os.environ.get("COMFYPARTY_ADMIN_TOKEN", "").strip()
        self.proxy_secret = os.environ.get("COMFYPARTY_PROXY_SECRET", "").strip()
        self.hdr_user_id = os.environ.get("COMFYPARTY_HEADER_USER_ID", "X-Auth-User-Id")
        self.hdr_user_name = os.environ.get("COMFYPARTY_HEADER_USER_NAME", "X-Auth-User-Name")
        self.hdr_user_role = os.environ.get("COMFYPARTY_HEADER_USER_ROLE", "X-Auth-User-Role")
        self.hdr_proxy_secret = os.environ.get("COMFYPARTY_HEADER_PROXY_SECRET", "X-ComfyParty-Proxy-Secret")

        # Remote portal cookie verification (e.g. XiaoGuoFan / agy-pot /api/me)
        self.remote_verify_url = os.environ.get("COMFYPARTY_AUTH_VERIFY_URL", "").strip()
        self.login_url = os.environ.get("COMFYPARTY_LOGIN_URL", "/").strip()
        self.portal_home_url = os.environ.get("COMFYPARTY_PORTAL_URL", "").strip()
        self.remote_id_field = os.environ.get("COMFYPARTY_AUTH_ID_FIELD", "user.id")
        self.remote_name_field = os.environ.get("COMFYPARTY_AUTH_NAME_FIELD", "user.username")
        self.remote_role_field = os.environ.get("COMFYPARTY_AUTH_ROLE_FIELD", "user.role")
        self.remote_admin_field = os.environ.get("COMFYPARTY_AUTH_ADMIN_FIELD", "user.isAdmin")
        self.remote_cache_ttl = int(os.environ.get("COMFYPARTY_AUTH_CACHE_TTL", "30"))
        self._remote_cache: dict[str, tuple[float, Optional[AuthUser]]] = {}

        self.cookie_name = "comfyparty_sess"
        self._http_session: Optional[aiohttp.ClientSession] = None

    async def start(self) -> None:
        if self.mode == "remote_cookie" and not self._http_session:
            timeout = aiohttp.ClientTimeout(total=6)
            self._http_session = aiohttp.ClientSession(timeout=timeout)

    async def close(self) -> None:
        if self._http_session:
            await self._http_session.close()
            self._http_session = None

    def sign_session(self, user: AuthUser) -> str:
        payload = json.dumps(
            {
                "uid": user.user_id,
                "name": user.username,
                "role": user.role,
                "exp": int(time.time()) + 86400 * 14,
            },
            separators=(",", ":"),
            ensure_ascii=False,
        ).encode("utf-8")
        b64 = payload.hex()
        sig = hmac.new(self.secret.encode("utf-8"), payload, hashlib.sha256).hexdigest()
        return f"{b64}.{sig}"

    def verify_session(self, raw: str) -> Optional[AuthUser]:
        if not raw or "." not in raw:
            return None
        try:
            b64, sig = raw.split(".", 1)
            payload = bytes.fromhex(b64)
            expected = hmac.new(self.secret.encode("utf-8"), payload, hashlib.sha256).hexdigest()
            if not hmac.compare_digest(sig, expected):
                return None
            data = json.loads(payload.decode("utf-8"))
            if int(data.get("exp", 0)) < int(time.time()):
                return None
            return AuthUser(
                user_id=str(data["uid"]),
                username=str(data["name"]),
                role=str(data.get("role", "member")),
                auth_via="cookie",
            )
        except Exception:
            return None

    def login_with_token(self, token: str, nickname: str) -> Optional[AuthUser]:
        tok = (token or "").strip()
        nick = (nickname or "").strip()[:32] or "画师"
        if self.admin_token and hmac.compare_digest(tok, self.admin_token):
            uid = "admin-" + hashlib.sha256(nick.encode("utf-8")).hexdigest()[:8]
            return AuthUser(user_id=uid, username=nick, role="admin", auth_via="token")
        if self.invite_token and hmac.compare_digest(tok, self.invite_token):
            uid = "u-" + hashlib.sha256(f"{tok}:{nick}".encode("utf-8")).hexdigest()[:10]
            return AuthUser(user_id=uid, username=nick, role="member", auth_via="token")
        return None

    async def authenticate(self, request: web.Request) -> Optional[AuthUser]:
        if self.mode == "none":
            dev_nick = request.cookies.get("comfyparty_nick", "").strip()[:32] or "本地用户"
            dev_uid = request.cookies.get("comfyparty_uid", "").strip()[:32] or "local-owner"
            return AuthUser(user_id=dev_uid, username=dev_nick, role="admin", auth_via="none")

        if self.mode == "token":
            sess = request.cookies.get(self.cookie_name, "")
            return self.verify_session(sess)

        if self.mode == "proxy_header":
            if self.proxy_secret:
                got = request.headers.get(self.hdr_proxy_secret, "")
                if not hmac.compare_digest(got, self.proxy_secret):
                    return None
            uid = request.headers.get(self.hdr_user_id, "").strip()
            if not uid:
                return None
            name = request.headers.get(self.hdr_user_name, "").strip() or uid
            role_raw = request.headers.get(self.hdr_user_role, "member").strip().lower()
            role = "admin" if role_raw in ("admin", "owner", "1", "true") else "member"
            return AuthUser(user_id=uid, username=name, role=role, auth_via="proxy_header")

        if self.mode == "remote_cookie":
            cookie_hdr = request.headers.get("Cookie", "").strip()
            if not cookie_hdr or not self.remote_verify_url:
                return None
            ck_hash = hashlib.sha256(cookie_hdr.encode("utf-8")).hexdigest()
            now = time.time()
            cached = self._remote_cache.get(ck_hash)
            if cached and cached[0] > now:
                return cached[1]
            user = await self._verify_remote_cookie(cookie_hdr)
            if len(self._remote_cache) > 1000:
                self._remote_cache = {k: v for k, v in self._remote_cache.items() if v[0] > now}
            self._remote_cache[ck_hash] = (now + (self.remote_cache_ttl if user else 5), user)
            return user

        return None

    async def _verify_remote_cookie(self, cookie_hdr: str) -> Optional[AuthUser]:
        if not self._http_session:
            await self.start()
        assert self._http_session is not None
        try:
            async with self._http_session.get(
                self.remote_verify_url,
                headers={"Cookie": cookie_hdr, "Accept": "application/json"},
                allow_redirects=False,
            ) as resp:
                if resp.status != 200:
                    return None
                data = await resp.json(content_type=None)
                if not isinstance(data, dict):
                    return None
                uid = (
                    _extract_dotted(data, self.remote_id_field)
                    or data.get("id")
                    or data.get("discord_id")
                    or _extract_dotted(data, "user.discord_id")
                )
                if uid is None or str(uid).strip() == "":
                    return None
                uname = (
                    _extract_dotted(data, self.remote_name_field)
                    or _extract_dotted(data, "user.display_name")
                    or _extract_dotted(data, "user.nickname")
                    or data.get("username")
                    or data.get("name")
                    or str(uid)
                )
                is_adm = bool(_extract_dotted(data, self.remote_admin_field))
                role_val = str(_extract_dotted(data, self.remote_role_field) or "").lower()
                if role_val in ("admin", "owner", "superadmin"):
                    is_adm = True
                return AuthUser(
                    user_id=str(uid),
                    username=str(uname),
                    role="admin" if is_adm else "member",
                    auth_via="remote_cookie",
                )
        except Exception:
            return None
