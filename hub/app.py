"""ComfyParty Hub — Distributed ComfyUI + co-located Ollama GPU sharing server.

Run:
  python hub/app.py
"""

from __future__ import annotations

import asyncio
import base64
import json
import os
import secrets
import time
import urllib.parse
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Optional

from aiohttp import WSMsgType, web

from auth import AuthManager, AuthUser
from db import HubDB
from prompts import STYLE_INSTRUCTIONS_ZH, build_expand_messages, build_translate_messages
from recipes import RECIPE_CATALOG, RECIPE_MAP, build_safe_workflow, match_inventory, recommended_max_loras
from storage import LocalDiskStorage

ROOT_DIR = Path(__file__).resolve().parent.parent
WEB_DIR = ROOT_DIR / "web"
WORKER_SCRIPT = ROOT_DIR / "worker" / "comfy_worker.py"
SETUP_SCRIPT = ROOT_DIR / "worker" / "setup_models.py"
DATA_DIR = Path(os.environ.get("COMFYPARTY_DATA_DIR", str(ROOT_DIR / "data")))

HOST = os.environ.get("COMFYPARTY_HOST", "127.0.0.1")
PORT = int(os.environ.get("COMFYPARTY_PORT", "18288"))
BASE_PATH = os.environ.get("COMFYPARTY_BASE_PATH", "").rstrip("/")
PUBLIC_URL = os.environ.get("COMFYPARTY_PUBLIC_URL", "").strip().rstrip("/")
SITE_TITLE = os.environ.get("COMFYPARTY_SITE_TITLE", "ComfyParty · 共享算力画室")
STATIC_WORKER_SECRET = os.environ.get("COMFYPARTY_WORKER_SECRET", "").strip()
JOB_TIMEOUT_SEC = int(os.environ.get("COMFYPARTY_JOB_TIMEOUT", "240"))
OWNER_WAIT_TIMEOUT_SEC = int(os.environ.get("COMFYPARTY_OWNER_WAIT_TIMEOUT", "600"))
LLM_TIMEOUT_SEC = int(os.environ.get("COMFYPARTY_LLM_TIMEOUT", "120"))
MAX_QUEUE_PER_WORKER = int(os.environ.get("COMFYPARTY_MAX_QUEUE", "12"))
STORAGE_TTL_HOURS = float(os.environ.get("COMFYPARTY_STORAGE_TTL_HOURS", "24"))
STORAGE_MAX_GB = float(os.environ.get("COMFYPARTY_STORAGE_MAX_GB", "20"))
MAX_UPLOAD_MB = int(os.environ.get("COMFYPARTY_MAX_UPLOAD_MB", "32"))


@dataclass
class ConnectedWorker:
    worker_id: str
    key_id: str
    owner_id: str
    owner_name: str
    name: str
    ws: web.WebSocketResponse
    gpu_name: str = "Unknown GPU"
    vram_total_gb: float = 0.0
    vram_free_gb: float = 0.0
    gpu_util_pct: Optional[int] = None
    comfy_version: str = ""
    allow_nsfw: bool = False
    owner_guard: bool = True
    max_loras: int = 4
    state: str = "idle"  # idle | busy_job | busy_owner | paused
    state_reason: str = ""
    inventory: dict[str, Any] = field(default_factory=dict)
    allowed_recipes: list[str] = field(default_factory=list)
    recipes: list[dict[str, Any]] = field(default_factory=list)
    ollama_models: list[dict[str, Any]] = field(default_factory=list)
    connected_at: float = field(default_factory=time.time)
    last_heartbeat: float = field(default_factory=time.time)
    jobs_completed: int = 0
    queue: asyncio.Queue[str] = field(default_factory=asyncio.Queue)
    queued_job_ids: list[str] = field(default_factory=list)
    active_job_id: Optional[str] = None
    active_llm_id: Optional[str] = None
    runner_task: Optional[asyncio.Task[Any]] = None

    def public_summary(self, viewer: Optional[AuthUser] = None) -> dict[str, Any]:
        can_control = bool(viewer and (viewer.is_admin or viewer.user_id == self.owner_id))
        return {
            "worker_id": self.worker_id,
            "name": self.name,
            "owner_name": self.owner_name,
            "can_control": can_control,
            "gpu_name": self.gpu_name,
            "vram_total_gb": self.vram_total_gb,
            "vram_free_gb": self.vram_free_gb,
            "gpu_util_pct": self.gpu_util_pct,
            "comfy_version": self.comfy_version,
            "allow_nsfw": self.allow_nsfw,
            "owner_guard": self.owner_guard,
            "max_loras": self.max_loras,
            "state": self.state,
            "state_reason": self.state_reason,
            "queue_depth": len(self.queued_job_ids),
            "max_queue": MAX_QUEUE_PER_WORKER,
            "active_job_id": self.active_job_id,
            "recipes": self.recipes,
            "ollama_ok": len(self.ollama_models) > 0,
            "ollama_models": self.ollama_models,
            "jobs_completed": self.jobs_completed,
            "uptime_sec": int(time.time() - self.connected_at),
            "last_heartbeat": int(self.last_heartbeat),
        }


@dataclass
class RenderJob:
    job_id: str
    user_id: str
    username: str
    worker_id: str
    worker_name: str
    recipe_id: str
    recipe_name: str
    model_name: str
    workflow: dict[str, Any]
    meta: dict[str, Any]
    is_public: bool = True
    state: str = "queued"  # queued | running | uploading | done | error | cancelled
    stage: str = "排队等待节点空闲…"
    queue_position: int = 0
    step: int = 0
    max_steps: int = 0
    percent: int = 0
    error: str = ""
    images: list[dict[str, Any]] = field(default_factory=list)
    created_at: float = field(default_factory=time.time)
    started_at: float = 0.0
    finished_at: float = 0.0
    upload_token: str = field(default_factory=lambda: secrets.token_urlsafe(18))
    done_event: asyncio.Event = field(default_factory=asyncio.Event)

    def to_public(self) -> dict[str, Any]:
        now = time.time()
        elapsed = (
            round(self.finished_at - self.created_at, 1)
            if self.finished_at
            else round(now - self.created_at, 1)
        )
        return {
            "job_id": self.job_id,
            "user_id": self.user_id,
            "username": self.username,
            "worker_id": self.worker_id,
            "worker_name": self.worker_name,
            "recipe_id": self.recipe_id,
            "recipe_name": self.recipe_name,
            "model_name": self.model_name,
            "state": self.state,
            "stage": self.stage,
            "queue_position": self.queue_position,
            "step": self.step,
            "max_steps": self.max_steps,
            "percent": self.percent,
            "error": self.error,
            "images": self.images,
            "elapsed_sec": elapsed,
            "meta": self.meta,
        }


class ComfyPartyHub:
    def __init__(self) -> None:
        self.auth = AuthManager()
        self.db = HubDB(DATA_DIR / "hub.db")
        self.storage = LocalDiskStorage(
            DATA_DIR / "images",
            ttl_hours=STORAGE_TTL_HOURS,
            max_gb=STORAGE_MAX_GB,
        )
        self.workers: dict[str, ConnectedWorker] = {}
        self.jobs: dict[str, RenderJob] = {}
        self.llm_waiters: dict[str, asyncio.Future[dict[str, Any]]] = {}
        self.sse_clients: set[asyncio.Queue[str]] = set()
        self._cleanup_task: Optional[asyncio.Task[Any]] = None

    async def start(self, _app: web.Application) -> None:
        await self.auth.start()
        self._cleanup_task = asyncio.create_task(self._maintenance_loop())

    async def stop(self, _app: web.Application) -> None:
        if self._cleanup_task:
            self._cleanup_task.cancel()
        for w in list(self.workers.values()):
            if w.runner_task:
                w.runner_task.cancel()
            try:
                await w.ws.close()
            except Exception:
                pass
        await self.auth.close()
        self.db.close()

    async def _maintenance_loop(self) -> None:
        while True:
            try:
                await asyncio.sleep(300)
                self.storage.cleanup()
                existing = {p.name for p in self.storage.root_dir.iterdir() if p.is_file()}
                self.db.prune_missing_gallery(existing)
                cutoff = time.time() - 3600
                stale = [jid for jid, j in self.jobs.items() if j.finished_at and j.finished_at < cutoff]
                for jid in stale:
                    self.jobs.pop(jid, None)
            except asyncio.CancelledError:
                break
            except Exception:
                pass

    def broadcast_sse(self, event: str, data: Any) -> None:
        payload = f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"
        dead: list[asyncio.Queue[str]] = []
        for q in self.sse_clients:
            try:
                q.put_nowait(payload)
            except asyncio.QueueFull:
                dead.append(q)
        for q in dead:
            self.sse_clients.discard(q)

    def broadcast_nodes(self) -> None:
        self.broadcast_sse(
            "nodes",
            {
                "online_count": len(self.workers),
                "workers": [w.public_summary() for w in self.workers.values()],
            },
        )

    def _refresh_queue_positions(self, worker: ConnectedWorker) -> None:
        """Recompute and broadcast live queue position for every waiting job on this worker."""
        waiting_idx = 0
        for jid in worker.queued_job_ids:
            j = self.jobs.get(jid)
            if not j or j.state != "queued":
                continue
            waiting_idx += 1
            ahead = (1 if worker.active_job_id else 0) + (waiting_idx - 1)
            j.queue_position = ahead
            if worker.state == "busy_owner":
                j.stage = f"排队中（前方 {ahead} 单 · 节点主人用卡中，空闲后自动开画）"
            elif ahead > 0:
                j.stage = f"排队中（前方还有 {ahead} 单，按顺序自动出图）"
            else:
                j.stage = "排在首位，准备开始渲染…"
            self.broadcast_sse("job", j.to_public())

    def pick_worker(
        self,
        recipe_id: str,
        preferred_worker_id: str = "auto",
        require_ollama: bool = False,
        allow_queue: bool = True,
    ) -> tuple[Optional[ConnectedWorker], Optional[dict[str, Any]], str]:
        if preferred_worker_id and preferred_worker_id != "auto":
            w = self.workers.get(preferred_worker_id)
            if not w:
                return None, None, "所选算力节点已离线"
            if w.state == "paused":
                return None, None, f"节点「{w.name}」主人已手动暂停接单"
            if allow_queue and len(w.queued_job_ids) >= MAX_QUEUE_PER_WORKER:
                return None, None, f"节点「{w.name}」排队已满（上限 {MAX_QUEUE_PER_WORKER} 单），请稍后再试或切换其他节点"
            if require_ollama and not w.ollama_models:
                return None, None, f"节点「{w.name}」未启用本地 Ollama 扩写"
            if recipe_id:
                rm = next((r for r in w.recipes if r["recipe_id"] == recipe_id), None)
                if not rm:
                    return None, None, f"节点「{w.name}」未安装「{recipe_id}」所需模型"
                return w, rm, ""
            return w, None, ""

        # Auto scheduling: prefer idle -> busy_job (shortest queue) -> busy_owner (queueable!)
        candidates: list[tuple[tuple[int, int, float], ConnectedWorker, Optional[dict[str, Any]]]] = []
        for w in self.workers.values():
            if w.state == "paused":
                continue
            if not allow_queue and w.state == "busy_owner":
                continue
            if allow_queue and len(w.queued_job_ids) >= MAX_QUEUE_PER_WORKER:
                continue
            if require_ollama and not w.ollama_models:
                continue
            rm = None
            if recipe_id:
                rm = next((r for r in w.recipes if r["recipe_id"] == recipe_id), None)
                if not rm:
                    continue
            state_rank = 0 if w.state == "idle" else (1 if w.state == "busy_job" else 2)
            score = (state_rank, len(w.queued_job_ids), -w.vram_free_gb)
            candidates.append((score, w, rm))

        if not candidates:
            if not self.workers:
                return None, None, "当前没有在线算力节点，请先启动至少一个 Worker 贡献端"
            if require_ollama:
                return None, None, "当前在线节点均未开启本地 Ollama 或已全部暂停"
            return None, None, f"当前没有支持「{RECIPE_MAP.get(recipe_id, {}).get('name', recipe_id)}」且未暂停的在线节点"

        candidates.sort(key=lambda x: x[0])
        _, best_w, best_rm = candidates[0]
        return best_w, best_rm, ""

    async def _worker_queue_loop(self, worker: ConnectedWorker) -> None:
        """Strictly serialize jobs per GPU worker, supporting full queueing & owner-first yielding."""
        try:
            while worker.worker_id in self.workers:
                job_id = await worker.queue.get()
                job = self.jobs.get(job_id)
                if not job or job.state in ("error", "cancelled"):
                    if job_id in worker.queued_job_ids:
                        worker.queued_job_ids.remove(job_id)
                    self._refresh_queue_positions(worker)
                    continue

                # Wait patiently if owner is using local GPU or temporarily paused
                wait_start = time.time()
                while worker.state in ("busy_owner", "paused"):
                    if worker.worker_id not in self.workers or job.state == "cancelled":
                        break
                    job.stage = (
                        "节点主人正在用显卡（已排首位，空闲后自动开画…）"
                        if worker.state == "busy_owner"
                        else "节点已暂停接单，等待主人恢复（可点击取消排队）…"
                    )
                    self.broadcast_sse("job", job.to_public())
                    if time.time() - wait_start > OWNER_WAIT_TIMEOUT_SEC:
                        job.state = "error"
                        job.error = f"等待节点空闲超过 {OWNER_WAIT_TIMEOUT_SEC // 60} 分钟，已自动退出排队"
                        job.finished_at = time.time()
                        job.done_event.set()
                        self.broadcast_sse("job", job.to_public())
                        break
                    await asyncio.sleep(2.5)

                if job.state in ("error", "cancelled") or worker.worker_id not in self.workers:
                    if job_id in worker.queued_job_ids:
                        worker.queued_job_ids.remove(job_id)
                    self._refresh_queue_positions(worker)
                    self.broadcast_nodes()
                    continue

                worker.active_job_id = job_id
                worker.state = "busy_job"
                worker.state_reason = f"正在渲染 {job.recipe_name}"
                job.state = "running"
                job.queue_position = 0
                job.started_at = time.time()
                job.stage = f"已派发到 {worker.name}，加载模型…"
                self._refresh_queue_positions(worker)
                self.broadcast_nodes()
                self.broadcast_sse("job", job.to_public())

                try:
                    await worker.ws.send_json(
                        {
                            "type": "job_submit",
                            "job_id": job.job_id,
                            "upload_token": job.upload_token,
                            "recipe_id": job.recipe_id,
                            "workflow": job.workflow,
                            "timeout_sec": JOB_TIMEOUT_SEC,
                        }
                    )
                    await asyncio.wait_for(job.done_event.wait(), timeout=JOB_TIMEOUT_SEC + 15)
                except asyncio.TimeoutError:
                    job.state = "error"
                    job.error = f"节点执行超时（>{JOB_TIMEOUT_SEC}s），已触发熔断"
                    job.finished_at = time.time()
                    try:
                        await worker.ws.send_json({"type": "job_cancel", "job_id": job.job_id})
                    except Exception:
                        pass
                except Exception as exc:
                    if job.state not in ("done", "cancelled"):
                        job.state = "error"
                        job.error = f"派发任务失败：{exc}"
                        job.finished_at = time.time()
                finally:
                    worker.active_job_id = None
                    if job_id in worker.queued_job_ids:
                        worker.queued_job_ids.remove(job_id)
                    if worker.state == "busy_job":
                        worker.state = "idle"
                        worker.state_reason = ""
                    self._refresh_queue_positions(worker)
                    self.broadcast_sse("job", job.to_public())
                    self.broadcast_nodes()
        except asyncio.CancelledError:
            pass

    async def run_node_llm(
        self,
        worker: ConnectedWorker,
        action: str,
        payload: dict[str, Any],
    ) -> dict[str, Any]:
        # Wait politely if the target GPU is currently rendering an image to avoid VRAM collision
        wait_start = time.time()
        while worker.active_job_id is not None and worker.worker_id in self.workers:
            if time.time() - wait_start > 90:
                raise web.HTTPGatewayTimeout(text="目标节点正在连续出图，等待扩写超时，请稍后再试")
            await asyncio.sleep(1.5)

        req_id = "llm_" + secrets.token_hex(6)
        fut: asyncio.Future[dict[str, Any]] = asyncio.get_running_loop().create_future()
        self.llm_waiters[req_id] = fut
        worker.active_llm_id = req_id
        try:
            await worker.ws.send_json(
                {
                    "type": "llm_request",
                    "req_id": req_id,
                    "action": action,
                    "payload": payload,
                }
            )
            return await asyncio.wait_for(fut, timeout=LLM_TIMEOUT_SEC)
        except asyncio.TimeoutError:
            raise web.HTTPGatewayTimeout(text="节点本地 Ollama 响应超时")
        finally:
            self.llm_waiters.pop(req_id, None)
            if worker.active_llm_id == req_id:
                worker.active_llm_id = None

    # ==================== HTTP & WS Handlers ====================

    async def _require_user(self, request: web.Request, redirect_html: bool = False) -> AuthUser:
        user = await self.auth.authenticate(request)
        if user:
            return user
        if redirect_html:
            if self.auth.mode == "token":
                raise web.HTTPFound("./login")
            raise web.HTTPFound(self.auth.login_url or "/")
        raise web.HTTPUnauthorized(
            text=json.dumps(
                {
                    "error": "login_required",
                    "message": "请先登录小锅饭后再访问共享算力画室",
                    "auth_mode": self.auth.mode,
                    "login_url": "./login" if self.auth.mode == "token" else (self.auth.login_url or "/"),
                },
                ensure_ascii=False,
            ),
            content_type="application/json",
        )

    async def handle_health(self, _request: web.Request) -> web.Response:
        return web.json_response(
            {
                "ok": True,
                "service": "comfyparty-hub",
                "online_workers": len(self.workers),
                "auth_mode": self.auth.mode,
                "storage": self.storage.stats(),
            }
        )

    async def handle_index(self, request: web.Request) -> web.StreamResponse:
        await self._require_user(request, redirect_html=True)
        return web.FileResponse(WEB_DIR / "index.html", headers={"Cache-Control": "no-store"})

    async def handle_login_page(self, request: web.Request) -> web.Response:
        if self.auth.mode != "token":
            raise web.HTTPFound("./")
        html = f"""<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>登录 · {SITE_TITLE}</title>
<link rel="stylesheet" href="./static/agy-ui.css">
<script src="./static/agy-ui-theme.js"></script>
<style>
  body{{display:grid;place-items:center;min-height:100vh;padding:18px;}}
  .login-box{{width:min(400px,100%);border-radius:var(--r-lg);padding:24px;display:flex;flex-direction:column;gap:14px;}}
</style>
</head>
<body>
<div class="glass login-box">
  <div class="brand" style="padding:0"><div class="brand-mark">CP</div><div><div class="brand-name">{SITE_TITLE}</div><div class="brand-sub">INVITE ACCESS</div></div></div>
  <div class="field"><label>你的昵称</label><input id="nick" type="text" placeholder="例如：阿泽" maxlength="24"></div>
  <div class="field"><label>访问口令 / 邀请码</label><input id="tok" type="password" placeholder="输入站长提供的口令"></div>
  <div id="err" style="color:var(--bad);font-size:12px;display:none"></div>
  <button class="btn primary" id="go">进入画室</button>
</div>
<script>
document.getElementById('go').onclick = async () => {{
  const err = document.getElementById('err'); err.style.display='none';
  const r = await fetch('./api/auth/login', {{method:'POST',headers:{{'Content-Type':'application/json'}},body:JSON.stringify({{nickname:document.getElementById('nick').value,token:document.getElementById('tok').value}})}});
  const d = await r.json();
  if(!r.ok){{ err.textContent = d.error || '口令错误'; err.style.display='block'; return; }}
  location.href = './';
}};
</script>
</body></html>"""
        return web.Response(text=html, content_type="text/html")

    async def handle_token_login(self, request: web.Request) -> web.Response:
        if self.auth.mode != "token":
            return web.json_response({"error": "当前未开启口令登录模式"}, status=400)
        body = await request.json()
        user = self.auth.login_with_token(body.get("token", ""), body.get("nickname", ""))
        if not user:
            return web.json_response({"error": "访问口令不正确"}, status=401)
        resp = web.json_response({"ok": True, "user": user.to_dict()})
        resp.set_cookie(
            self.auth.cookie_name,
            self.auth.sign_session(user),
            httponly=True,
            samesite="Lax",
            max_age=86400 * 14,
            path="/",
        )
        return resp

    async def handle_logout(self, _request: web.Request) -> web.Response:
        resp = web.json_response({"ok": True})
        resp.del_cookie(self.auth.cookie_name, path="/")
        return resp

    async def handle_bootstrap(self, request: web.Request) -> web.Response:
        user = await self._require_user(request)
        workers = [w.public_summary(viewer=user) for w in self.workers.values()]
        online_recipe_counts: dict[str, int] = {}
        for w in self.workers.values():
            for rm in w.recipes:
                rid = rm["recipe_id"]
                online_recipe_counts[rid] = online_recipe_counts.get(rid, 0) + 1

        recipes_out = []
        for rec in RECIPE_CATALOG:
            recipes_out.append(
                {
                    "id": rec["id"],
                    "name": rec["name"],
                    "family": rec["family"],
                    "badge": rec["badge"],
                    "description": rec["description"],
                    "default_lang": rec["default_lang"],
                    "prompt_mode": rec["prompt_mode"],
                    "default_style": rec["default_style"],
                    "default_width": rec["default_width"],
                    "default_height": rec["default_height"],
                    "default_steps": rec["default_steps"],
                    "min_steps": rec["min_steps"],
                    "max_steps": rec["max_steps"],
                    "default_cfg": rec["default_cfg"],
                    "default_negative": rec["default_negative"],
                    "online_nodes": online_recipe_counts.get(rec["id"], 0),
                    "starter_hint": rec.get("starter_hint", {}),
                }
            )

        return web.json_response(
            {
                "site_title": SITE_TITLE,
                "portal_home_url": self.auth.portal_home_url,
                "auth_mode": self.auth.mode,
                "user": user.to_dict(),
                "workers": workers,
                "recipes": recipes_out,
                "styles": list(STYLE_INSTRUCTIONS_ZH.keys()),
                "storage": self.storage.stats(),
            }
        )

    async def handle_nodes(self, request: web.Request) -> web.Response:
        user = await self._require_user(request)
        return web.json_response(
            {"workers": [w.public_summary(viewer=user) for w in self.workers.values()]}
        )

    async def handle_node_control(self, request: web.Request) -> web.Response:
        user = await self._require_user(request)
        wid = request.match_info["worker_id"]
        w = self.workers.get(wid)
        if not w:
            return web.json_response({"error": "节点不存在或已离线"}, status=404)
        if not (user.is_admin or user.user_id == w.owner_id):
            return web.json_response({"error": "仅节点主人或管理员可操作该节点"}, status=403)
        body = await request.json()
        action = str(body.get("action") or "")
        if action not in ("pause", "resume", "toggle_nsfw"):
            return web.json_response({"error": "不支持的控制指令"}, status=400)
        await w.ws.send_json({"type": "control", "action": action, "value": body.get("value")})
        if action == "pause":
            w.state = "paused"
            w.state_reason = "主人已暂停接单"
        elif action == "resume" and w.state == "paused":
            w.state = "idle"
            w.state_reason = ""
        elif action == "toggle_nsfw":
            w.allow_nsfw = bool(body.get("value"))
        self.broadcast_nodes()
        return web.json_response({"ok": True, "worker": w.public_summary(viewer=user)})

    async def handle_expand(self, request: web.Request) -> web.Response:
        await self._require_user(request)
        body = await request.json()
        idea = str(body.get("idea") or "").strip()
        if not idea:
            return web.json_response({"error": "请先输入画面想法"}, status=400)
        recipe_id = str(body.get("recipe_id") or "")
        rec = RECIPE_MAP.get(recipe_id, {})
        style = str(body.get("style") or rec.get("default_style") or "二次元2.5D")
        lang = "en" if body.get("lang") == "en" else "zh"
        prompt_mode = str(rec.get("prompt_mode") or "natural")
        variants = max(1, min(3, int(body.get("variants") or 1)))
        preferred_wid = str(body.get("worker_id") or "auto")
        llm_model = str(body.get("ollama_model") or "").strip()

        worker, _, err = self.pick_worker(
            recipe_id if preferred_wid != "auto" else "",
            preferred_wid,
            require_ollama=True,
            allow_queue=True,
        )
        if not worker:
            worker, _, err = self.pick_worker("", "auto", require_ollama=True, allow_queue=True)
            if not worker:
                return web.json_response({"error": err or "当前没有开启本地 Ollama 扩写的在线节点"}, status=503)

        if not llm_model:
            llm_model = worker.ollama_models[0]["name"]

        t0 = time.time()
        results = []
        base_seed = int(time.time()) % 1000000
        for idx in range(variants):
            is_last = idx == variants - 1
            msgs = build_expand_messages(idea, style=style, lang=lang, prompt_mode=prompt_mode, variant_index=idx)
            res = await self.run_node_llm(
                worker,
                "chat",
                {
                    "model": llm_model,
                    "messages": msgs,
                    "seed": base_seed + idx * 137,
                    "temperature": 0.78,
                    "num_predict": 340,
                    "keep_alive": "60s" if (not is_last or lang == "en") else 0,
                },
            )
            if not res.get("ok"):
                return web.json_response({"error": res.get("error") or "节点 Ollama 扩写失败"}, status=502)
            txt = res.get("text", "")
            zh_preview = ""
            if lang == "en" and txt:
                tr_res = await self.run_node_llm(
                    worker,
                    "chat",
                    {
                        "model": llm_model,
                        "messages": build_translate_messages(txt, target="zh"),
                        "temperature": 0.2,
                        "num_predict": 320,
                        "keep_alive": 0 if is_last else "60s",
                    },
                )
                if tr_res.get("ok"):
                    zh_preview = tr_res.get("text", "")
            results.append({"index": idx + 1, "text": txt, "zh_preview": zh_preview})

        return web.json_response(
            {
                "ok": True,
                "worker_id": worker.worker_id,
                "worker_name": worker.name,
                "model": llm_model,
                "lang": lang,
                "elapsed_sec": round(time.time() - t0, 2),
                "variants": results,
            }
        )

    async def handle_translate(self, request: web.Request) -> web.Response:
        await self._require_user(request)
        body = await request.json()
        text = str(body.get("text") or "").strip()
        if not text:
            return web.json_response({"error": "内容为空"}, status=400)
        target = "en" if body.get("target") == "en" else "zh"
        preferred_wid = str(body.get("worker_id") or "auto")
        worker, _, err = self.pick_worker("", preferred_wid, require_ollama=True, allow_queue=True)
        if not worker:
            worker, _, err = self.pick_worker("", "auto", require_ollama=True, allow_queue=True)
            if not worker:
                return web.json_response({"error": err or "没有可用的 Ollama 节点"}, status=503)

        llm_model = str(body.get("ollama_model") or "").strip() or worker.ollama_models[0]["name"]
        t0 = time.time()
        res = await self.run_node_llm(
            worker,
            "chat",
            {
                "model": llm_model,
                "messages": build_translate_messages(text, target=target),
                "temperature": 0.2,
                "num_predict": 360,
                "keep_alive": 0,
            },
        )
        if not res.get("ok"):
            return web.json_response({"error": res.get("error") or "翻译失败"}, status=502)
        return web.json_response(
            {
                "ok": True,
                "worker_name": worker.name,
                "text": res.get("text", ""),
                "elapsed_sec": round(time.time() - t0, 2),
            }
        )

    async def handle_generate(self, request: web.Request) -> web.Response:
        user = await self._require_user(request)
        body = await request.json()
        recipe_id = str(body.get("recipe_id") or "moss_2d").strip()
        preferred_wid = str(body.get("worker_id") or "auto").strip()
        is_public = bool(body.get("is_public", True))

        worker, wmatch, err = self.pick_worker(recipe_id, preferred_wid, require_ollama=False, allow_queue=True)
        if not worker or not wmatch:
            return web.json_response({"error": err or "没有可用的匹配节点"}, status=503)

        job_id = f"cp_{int(time.time())}_{secrets.token_hex(4)}"
        try:
            workflow, meta = build_safe_workflow(
                recipe_id, wmatch, worker.inventory, body, job_id, max_loras=worker.max_loras
            )
        except Exception as exc:
            return web.json_response({"error": str(exc)}, status=400)

        ahead = len(worker.queued_job_ids)
        if worker.state == "busy_owner":
            init_stage = f"已入队排队（前方 {ahead} 单 · 节点主人用卡中，空闲后自动开画）"
        elif ahead > 0 or worker.active_job_id:
            init_stage = f"已入队排队（前方 {ahead} 单，按顺序自动出图）"
        else:
            init_stage = f"已进入 {worker.name}，准备开始渲染…"

        job = RenderJob(
            job_id=job_id,
            user_id=user.user_id,
            username=user.username,
            worker_id=worker.worker_id,
            worker_name=worker.name,
            recipe_id=recipe_id,
            recipe_name=meta["recipe_name"],
            model_name=meta["model_name"],
            workflow=workflow,
            meta=meta,
            is_public=is_public,
            queue_position=ahead,
            stage=init_stage,
        )
        self.jobs[job_id] = job
        worker.queued_job_ids.append(job_id)
        await worker.queue.put(job_id)
        self._refresh_queue_positions(worker)
        self.broadcast_nodes()
        self.broadcast_sse("job", job.to_public())
        return web.json_response({"ok": True, "job": job.to_public()})

    async def handle_job_status(self, request: web.Request) -> web.Response:
        await self._require_user(request)
        jid = request.match_info["job_id"]
        job = self.jobs.get(jid)
        if not job:
            return web.json_response({"error": "任务不存在或已过期"}, status=404)
        return web.json_response(job.to_public())

    async def handle_job_cancel(self, request: web.Request) -> web.Response:
        user = await self._require_user(request)
        jid = request.match_info["job_id"]
        job = self.jobs.get(jid)
        if not job:
            return web.json_response({"error": "任务不存在"}, status=404)
        if not (user.is_admin or job.user_id == user.user_id):
            return web.json_response({"error": "仅任务本人或管理员可取消"}, status=403)
        if job.state in ("done", "error", "cancelled"):
            return web.json_response({"ok": True, "job": job.to_public()})

        was_running = job.state == "running"
        job.state = "cancelled"
        job.stage = "已由用户取消"
        job.error = "已取消排队"
        job.finished_at = time.time()
        job.done_event.set()

        w = self.workers.get(job.worker_id)
        if w:
            if jid in w.queued_job_ids:
                w.queued_job_ids.remove(jid)
            if was_running:
                try:
                    await w.ws.send_json({"type": "job_cancel", "job_id": jid})
                except Exception:
                    pass
            self._refresh_queue_positions(w)
            self.broadcast_nodes()

        self.broadcast_sse("job", job.to_public())
        return web.json_response({"ok": True, "job": job.to_public()})

    async def handle_events_sse(self, request: web.Request) -> web.StreamResponse:
        user = await self._require_user(request)
        resp = web.StreamResponse(
            status=200,
            reason="OK",
            headers={
                "Content-Type": "text/event-stream; charset=utf-8",
                "Cache-Control": "no-cache",
                "Connection": "keep-alive",
                "X-Accel-Buffering": "no",
            },
        )
        await resp.prepare(request)
        q: asyncio.Queue[str] = asyncio.Queue(maxsize=64)
        self.sse_clients.add(q)
        try:
            init_payload = json.dumps(
                {
                    "online_count": len(self.workers),
                    "workers": [w.public_summary(viewer=user) for w in self.workers.values()],
                },
                ensure_ascii=False,
            )
            await resp.write(f"event: nodes\ndata: {init_payload}\n\n".encode("utf-8"))
            while True:
                try:
                    msg = await asyncio.wait_for(q.get(), timeout=20)
                    await resp.write(msg.encode("utf-8"))
                except asyncio.TimeoutError:
                    await resp.write(b": keepalive\n\n")
        except (asyncio.CancelledError, ConnectionResetError):
            pass
        finally:
            self.sse_clients.discard(q)
        return resp

    async def handle_worker_upload(self, request: web.Request) -> web.Response:
        jid = request.match_info["job_id"]
        job = self.jobs.get(jid)
        if not job:
            return web.json_response({"error": "unknown_job"}, status=404)
        tok = request.headers.get("X-Upload-Token", "")
        if not tok or not secrets.compare_digest(tok, job.upload_token):
            return web.json_response({"error": "forbidden"}, status=403)
        raw = await request.read()
        if not raw or len(raw) > MAX_UPLOAD_MB * 1024 * 1024:
            return web.json_response({"error": "invalid_image_size"}, status=400)
        idx = len(job.images) + 1
        fname = f"{job.job_id}_{idx}.png"
        saved_key = self.storage.save_image(fname, raw)
        img_entry = {"filename": saved_key, "url": f"./api/images/{urllib.parse.quote(saved_key)}"}
        job.images.append(img_entry)
        return web.json_response({"ok": True, "image": img_entry})

    async def handle_get_image(self, request: web.Request) -> web.Response:
        user = await self._require_user(request)
        fn = urllib.parse.unquote(request.match_info["filename"])
        meta = self.db.get_gallery_by_filename(fn)
        if meta and not meta["is_public"] and meta["user_id"] != user.user_id and not user.is_admin:
            return web.json_response({"error": "该图片仅作者本人可见"}, status=403)
        raw = self.storage.read_image(fn)
        if raw is None:
            return web.Response(status=404, text="Not Found")
        ctype = "image/png" if fn.lower().endswith(".png") else "image/webp" if fn.lower().endswith(".webp") else "image/jpeg"
        return web.Response(
            body=raw,
            content_type=ctype,
            headers={"Cache-Control": "private, max-age=3600"},
        )

    async def handle_gallery(self, request: web.Request) -> web.Response:
        user = await self._require_user(request)
        scope = request.query.get("scope", "all")
        existing = {p.name for p in self.storage.root_dir.iterdir() if p.is_file()}
        items = self.db.list_gallery(user.user_id, scope=scope, limit=60, existing_filenames=existing)
        for item in items:
            item["url"] = f"./api/images/{urllib.parse.quote(item['filename'])}"
            item["can_delete"] = bool(user.is_admin or item["user_id"] == user.user_id)
        return web.json_response({"items": items, "storage": self.storage.stats()})

    async def handle_delete_gallery(self, request: web.Request) -> web.Response:
        user = await self._require_user(request)
        fn = urllib.parse.unquote(request.match_info["filename"])
        ok = self.db.delete_gallery_item(fn, user.user_id, is_admin=user.is_admin)
        if not ok:
            return web.json_response({"error": "无权删除或图片不存在"}, status=403)
        self.storage.delete_image(fn)
        return web.json_response({"ok": True})

    async def handle_favorites_list(self, request: web.Request) -> web.Response:
        user = await self._require_user(request)
        return web.json_response({"items": self.db.list_favorites(user.user_id)})

    async def handle_favorites_add(self, request: web.Request) -> web.Response:
        user = await self._require_user(request)
        body = await request.json()
        if not str(body.get("prompt") or "").strip():
            return web.json_response({"error": "提示词不能为空"}, status=400)
        item = self.db.add_favorite(user.user_id, body)
        return web.json_response({"ok": True, "item": item})

    async def handle_favorites_delete(self, request: web.Request) -> web.Response:
        user = await self._require_user(request)
        fid = request.match_info["fav_id"]
        ok = self.db.delete_favorite(fid, user.user_id, is_admin=user.is_admin)
        if not ok:
            return web.json_response({"error": "无权删除或不存在"}, status=403)
        return web.json_response({"ok": True})

    async def handle_worker_keys_list(self, request: web.Request) -> web.Response:
        user = await self._require_user(request)
        return web.json_response({"keys": self.db.list_worker_keys(user.user_id, is_admin=user.is_admin)})

    async def handle_worker_keys_create(self, request: web.Request) -> web.Response:
        user = await self._require_user(request)
        body = await request.json()
        label = str(body.get("label") or f"{user.username}的显卡").strip()
        created = self.db.create_worker_key(user.user_id, user.username, label)
        return web.json_response({"ok": True, "key": created})

    async def handle_worker_keys_revoke(self, request: web.Request) -> web.Response:
        user = await self._require_user(request)
        kid = request.match_info["key_id"]
        ok = self.db.revoke_worker_key(kid, user.user_id, is_admin=user.is_admin)
        if not ok:
            return web.json_response({"error": "无权吊销或密钥不存在"}, status=403)
        for wid, w in list(self.workers.items()):
            if w.key_id == kid:
                try:
                    await w.ws.close(code=4003, message=b"key revoked")
                except Exception:
                    pass
        return web.json_response({"ok": True})

    async def handle_download_worker(self, request: web.Request) -> web.Response:
        await self._require_user(request)
        if not WORKER_SCRIPT.is_file():
            return web.Response(status=404, text="Worker script not found")
        script_text = WORKER_SCRIPT.read_text(encoding="utf-8")

        # Auto-inject this Hub's public URL into downloaded worker script (keeps open-source repo clean!)
        hub_url = PUBLIC_URL
        if not hub_url:
            q_hub = str(request.query.get("hub") or "").strip().rstrip("/")
            if q_hub.startswith(("http://", "https://")) and len(q_hub) <= 200 and "\n" not in q_hub and "\r" not in q_hub:
                hub_url = q_hub
            else:
                proto = request.headers.get("X-Forwarded-Proto", request.scheme)
                host = request.headers.get("X-Forwarded-Host", request.host)
                hub_url = f"{proto}://{host}{BASE_PATH}".rstrip("/")

        if hub_url:
            safe_url_lit = json.dumps(hub_url, ensure_ascii=False)
            safe_name_lit = json.dumps(SITE_TITLE.split("·")[0].strip() or "默认推荐中转站", ensure_ascii=False)
            script_text = script_text.replace('DEFAULT_HUB_URL = ""', f"DEFAULT_HUB_URL = {safe_url_lit}", 1)
            script_text = script_text.replace('DEFAULT_HUB_LABEL = ""', f"DEFAULT_HUB_LABEL = {safe_name_lit}", 1)

        return web.Response(
            text=script_text,
            content_type="text/x-python",
            headers={"Content-Disposition": 'attachment; filename="comfy_worker.py"'},
        )

    async def handle_download_setup_script(self, request: web.Request) -> web.Response:
        await self._require_user(request)
        if not SETUP_SCRIPT.is_file():
            return web.Response(status=404, text="Setup script not found")
        return web.Response(
            text=SETUP_SCRIPT.read_text(encoding="utf-8"),
            content_type="text/x-python",
            headers={"Content-Disposition": 'attachment; filename="setup_models.py"'},
        )

    # ==================== Worker WebSocket Endpoint ====================

    async def handle_worker_ws(self, request: web.Request) -> web.WebSocketResponse:
        ws = web.WebSocketResponse(max_msg_size=MAX_UPLOAD_MB * 1024 * 1024, heartbeat=25.0)
        await ws.prepare(request)

        worker: Optional[ConnectedWorker] = None
        try:
            first_msg = await asyncio.wait_for(ws.receive(), timeout=15)
            if first_msg.type != WSMsgType.TEXT:
                await ws.close(code=4000, message=b"expected hello json")
                return ws
            hello = json.loads(first_msg.data)
            if hello.get("type") != "hello":
                await ws.close(code=4000, message=b"expected hello")
                return ws

            raw_key = str(hello.get("worker_key") or "").strip()
            key_row = self.db.verify_worker_key(raw_key)
            if key_row:
                key_id = key_row["id"]
                owner_id = key_row["owner_id"]
                owner_name = key_row["owner_name"]
                default_name = key_row["label"]
            elif STATIC_WORKER_SECRET and secrets.compare_digest(raw_key, STATIC_WORKER_SECRET):
                key_id = ""
                owner_id = "static-admin"
                owner_name = str(hello.get("owner_name") or "站长")[:24]
                default_name = str(hello.get("name") or "共享节点")[:32]
            elif self.auth.mode == "none" and not STATIC_WORKER_SECRET:
                key_id = ""
                owner_id = "local-owner"
                owner_name = str(hello.get("owner_name") or "本地主人")[:24]
                default_name = str(hello.get("name") or "本机显卡")[:32]
            else:
                await ws.send_json({"type": "error", "error": "Worker 密钥无效或已被吊销"})
                await ws.close(code=4001, message=b"invalid key")
                return ws

            wid = "node_" + secrets.token_hex(5)
            node_name = str(hello.get("name") or default_name).strip()[:36] or default_name
            vram_total = float(hello.get("vram_total_gb") or 0)
            req_max_loras = int(hello.get("max_loras") or 0)
            max_loras = max(0, min(16, req_max_loras)) if req_max_loras > 0 else recommended_max_loras(vram_total)
            inv = hello.get("inventory") or {}
            allowed_recipes = list(hello.get("allowed_recipes") or [])
            matched_recipes = match_inventory(inv, allowed_recipes, max_loras=max_loras)

            worker = ConnectedWorker(
                worker_id=wid,
                key_id=key_id,
                owner_id=owner_id,
                owner_name=owner_name,
                name=node_name,
                ws=ws,
                gpu_name=str(hello.get("gpu_name") or "GPU")[:60],
                vram_total_gb=vram_total,
                vram_free_gb=float(hello.get("vram_free_gb") or 0),
                gpu_util_pct=hello.get("gpu_util_pct"),
                comfy_version=str(hello.get("comfy_version") or ""),
                allow_nsfw=bool(hello.get("allow_nsfw", False)),
                owner_guard=bool(hello.get("owner_guard", True)),
                max_loras=max_loras,
                state=str(hello.get("state") or "idle"),
                state_reason=str(hello.get("state_reason") or ""),
                inventory=inv,
                allowed_recipes=allowed_recipes,
                recipes=matched_recipes,
                ollama_models=list(hello.get("ollama_models") or []),
                jobs_completed=int((key_row or {}).get("jobs_completed", 0)),
            )
            self.workers[wid] = worker
            worker.runner_task = asyncio.create_task(self._worker_queue_loop(worker))

            await ws.send_json(
                {
                    "type": "welcome",
                    "worker_id": wid,
                    "max_loras": max_loras,
                    "matched_recipes": [r["recipe_id"] for r in matched_recipes],
                    "message": f"已接入 {SITE_TITLE}，自动点亮 {len(matched_recipes)} 套模型配方（LoRA 上限 {max_loras} 个）",
                }
            )
            print(
                f"[Hub] Worker connected: {node_name} ({wid}) GPU={worker.gpu_name} max_loras={max_loras} "
                f"recipes={[r['recipe_id'] for r in matched_recipes]} ollama={len(worker.ollama_models)}",
                flush=True,
            )
            self.broadcast_nodes()

            async for msg in ws:
                if msg.type == WSMsgType.TEXT:
                    data = json.loads(msg.data)
                    await self._on_worker_message(worker, data)
                elif msg.type in (WSMsgType.ERROR, WSMsgType.CLOSE):
                    break
        except asyncio.TimeoutError:
            pass
        except Exception as exc:
            print(f"[Hub] Worker WS error: {exc}", flush=True)
        finally:
            if worker and worker.worker_id in self.workers:
                self.workers.pop(worker.worker_id, None)
                if worker.runner_task:
                    worker.runner_task.cancel()
                for jid in list(set(([worker.active_job_id] if worker.active_job_id else []) + worker.queued_job_ids)):
                    j = self.jobs.get(jid)
                    if j and j.state not in ("done", "error", "cancelled"):
                        j.state = "error"
                        j.error = f"节点「{worker.name}」中途离线，任务已中断"
                        j.finished_at = time.time()
                        j.done_event.set()
                        self.broadcast_sse("job", j.to_public())
                if worker.active_llm_id and worker.active_llm_id in self.llm_waiters:
                    fut = self.llm_waiters[worker.active_llm_id]
                    if not fut.done():
                        fut.set_result({"ok": False, "error": f"节点「{worker.name}」离线"})
                print(f"[Hub] Worker disconnected: {worker.name} ({worker.worker_id})", flush=True)
                self.broadcast_nodes()
        return ws

    async def _on_worker_message(self, worker: ConnectedWorker, data: dict[str, Any]) -> None:
        mtype = data.get("type")

        if mtype == "heartbeat":
            worker.last_heartbeat = time.time()
            if "vram_free_gb" in data and data["vram_free_gb"] is not None:
                worker.vram_free_gb = float(data["vram_free_gb"])
            if "gpu_util_pct" in data:
                worker.gpu_util_pct = data["gpu_util_pct"]
            reported_state = str(data.get("state") or "")
            if reported_state in ("idle", "busy_owner", "paused"):
                if not worker.active_job_id:
                    worker.state = reported_state
                    worker.state_reason = str(data.get("state_reason") or "")
            if "ollama_models" in data and isinstance(data["ollama_models"], list):
                worker.ollama_models = data["ollama_models"]
            if "inventory" in data and isinstance(data["inventory"], dict):
                worker.inventory = data["inventory"]
                worker.recipes = match_inventory(worker.inventory, worker.allowed_recipes, max_loras=worker.max_loras)
            self.broadcast_nodes()
            return

        if mtype == "job_progress":
            job = self.jobs.get(str(data.get("job_id") or ""))
            if not job or job.state == "cancelled":
                return
            job.stage = str(data.get("stage") or job.stage)
            if "step" in data:
                job.step = int(data["step"] or 0)
            if "max_steps" in data:
                job.max_steps = int(data["max_steps"] or 0)
            if "percent" in data:
                job.percent = max(0, min(100, int(data["percent"] or 0)))
            self.broadcast_sse("job", job.to_public())
            return

        if mtype == "job_result":
            job = self.jobs.get(str(data.get("job_id") or ""))
            if not job or job.state == "cancelled":
                return
            if data.get("ok"):
                for idx, b64 in enumerate(data.get("images_b64") or [], 1):
                    raw = base64.b64decode(b64)
                    fname = f"{job.job_id}_{len(job.images) + idx}.png"
                    saved_key = self.storage.save_image(fname, raw)
                    job.images.append(
                        {"filename": saved_key, "url": f"./api/images/{urllib.parse.quote(saved_key)}"}
                    )
                job.state = "done"
                job.percent = 100
                job.stage = "出图完成"
                job.finished_at = time.time()
                worker.jobs_completed += 1
                self.db.increment_worker_jobs(worker.key_id)
                elapsed = round(job.finished_at - job.started_at, 1) if job.started_at else 0.0
                for img in job.images:
                    self.db.add_gallery_item(
                        {
                            "id": f"img_{secrets.token_hex(6)}",
                            "filename": img["filename"],
                            "user_id": job.user_id,
                            "username": job.username,
                            "worker_id": worker.worker_id,
                            "worker_name": worker.name,
                            "recipe_id": job.recipe_id,
                            "recipe_name": job.recipe_name,
                            "model_name": job.model_name,
                            "prompt": job.meta["prompt"],
                            "negative": job.meta.get("negative", ""),
                            "width": job.meta["width"],
                            "height": job.meta["height"],
                            "steps": job.meta["steps"],
                            "seed": job.meta["seed"],
                            "elapsed_sec": elapsed,
                            "is_public": job.is_public,
                            "created_at": int(time.time()),
                        }
                    )
                self.broadcast_sse("gallery_new", {"job_id": job.job_id, "images": job.images})
            else:
                job.state = "error"
                job.error = str(data.get("error") or "节点出图失败")
                job.finished_at = time.time()
            job.done_event.set()
            return

        if mtype == "llm_result":
            req_id = str(data.get("req_id") or "")
            fut = self.llm_waiters.get(req_id)
            if fut and not fut.done():
                fut.set_result(data)
            return


def create_app() -> web.Application:
    hub = ComfyPartyHub()
    app = web.Application(client_max_size=MAX_UPLOAD_MB * 1024 * 1024)
    app.on_startup.append(hub.start)
    app.on_shutdown.append(hub.stop)

    def add_routes(prefix: str = "") -> None:
        p = prefix.rstrip("/")
        app.router.add_get(f"{p}/", hub.handle_index)
        if p:
            app.router.add_get(p, lambda _r: web.HTTPFound(f"{p}/"))
        app.router.add_get(f"{p}/login", hub.handle_login_page)
        app.router.add_get(f"{p}/healthz", hub.handle_health)
        app.router.add_post(f"{p}/api/auth/login", hub.handle_token_login)
        app.router.add_post(f"{p}/api/auth/logout", hub.handle_logout)
        app.router.add_get(f"{p}/api/bootstrap", hub.handle_bootstrap)
        app.router.add_get(f"{p}/api/nodes", hub.handle_nodes)
        app.router.add_post(f"{p}/api/nodes/{{worker_id}}/control", hub.handle_node_control)
        app.router.add_post(f"{p}/api/expand", hub.handle_expand)
        app.router.add_post(f"{p}/api/translate", hub.handle_translate)
        app.router.add_post(f"{p}/api/generate", hub.handle_generate)
        app.router.add_get(f"{p}/api/jobs/{{job_id}}", hub.handle_job_status)
        app.router.add_post(f"{p}/api/jobs/{{job_id}}/cancel", hub.handle_job_cancel)
        app.router.add_get(f"{p}/api/events", hub.handle_events_sse)
        app.router.add_post(f"{p}/api/worker/upload/{{job_id}}", hub.handle_worker_upload)
        app.router.add_get(f"{p}/api/images/{{filename}}", hub.handle_get_image)
        app.router.add_get(f"{p}/api/gallery", hub.handle_gallery)
        app.router.add_delete(f"{p}/api/gallery/{{filename}}", hub.handle_delete_gallery)
        app.router.add_get(f"{p}/api/favorites", hub.handle_favorites_list)
        app.router.add_post(f"{p}/api/favorites", hub.handle_favorites_add)
        app.router.add_delete(f"{p}/api/favorites/{{fav_id}}", hub.handle_favorites_delete)
        app.router.add_get(f"{p}/api/worker-keys", hub.handle_worker_keys_list)
        app.router.add_post(f"{p}/api/worker-keys", hub.handle_worker_keys_create)
        app.router.add_delete(f"{p}/api/worker-keys/{{key_id}}", hub.handle_worker_keys_revoke)
        app.router.add_get(f"{p}/api/worker-script", hub.handle_download_worker)
        app.router.add_get(f"{p}/api/setup-script", hub.handle_download_setup_script)
        app.router.add_get(f"{p}/ws/worker", hub.handle_worker_ws)
        app.router.add_static(f"{p}/static", WEB_DIR / "static", show_index=False)

    add_routes("")
    if BASE_PATH:
        add_routes(BASE_PATH)
    return app


def main() -> None:
    app = create_app()
    print(
        f"[ComfyParty Hub] http://{HOST}:{PORT}{BASE_PATH}/ "
        f"(auth={os.environ.get('COMFYPARTY_AUTH_MODE', 'none')}, data={DATA_DIR})",
        flush=True,
    )
    web.run_app(app, host=HOST, port=PORT, print=None)


if __name__ == "__main__":
    main()
