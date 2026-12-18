#!/usr/bin/env python3
"""ComfyParty Worker — Zero-dependency cross-platform GPU & Ollama contributor client
with built-in local agy-ui Web Dashboard (http://127.0.0.1:18289/).

Requirements: Python 3.9+ standard library ONLY (no pip install needed!).
Features:
  - Built-in local Web Control Panel (http://127.0.0.1:18289/): one-click Online/Offline,
    Pause/Resume, recipe checkboxes, private LoRA exclusion preview & live logs
  - Outbound ws:// / wss:// connection to ComfyParty Hub (no public IP / port forwarding needed)
  - Auto-discovers existing ComfyUI models, CLIPs, VAEs, LoRAs & local Ollama LLMs
  - Local strict SAFE_NODE_WHITELIST verification + VRAM-aware max_loras hardware cap
  - Privacy filtering (--exclude-loras / --exclude-unets) at scan time & execution time
  - Owner-first GPU priority (ComfyUI queue + true external VRAM/GPU guard, ignores ComfyUI's own idle cache)

Quick start:
  python comfy_worker.py                        # Opens local control panel at http://127.0.0.1:18289/
  python comfy_worker.py --config worker.local.json --auto-online
"""

from __future__ import annotations

import argparse
import base64
import collections
import hashlib
import http.server
import json
import os
import re
import secrets
import socket
import ssl
import struct
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import webbrowser
from pathlib import Path
from typing import Any, Optional

# Optional pre-filled Hub URL (dynamically injected when downloaded from a deployed Hub; empty in open-source repo)
DEFAULT_HUB_URL = ""
DEFAULT_HUB_LABEL = ""

# ==============================================================================
# 1. Local Security Whitelist (independently enforced by Worker!)
# ==============================================================================
SAFE_NODE_WHITELIST: frozenset[str] = frozenset(
    {
        "CheckpointLoaderSimple",
        "UNETLoader",
        "CLIPLoader",
        "VAELoader",
        "LoraLoaderModelOnly",
        "LoraLoader",
        "CLIPTextEncode",
        "ConditioningZeroOut",
        "FluxGuidance",
        "EmptyLatentImage",
        "EmptySD3LatentImage",
        "EmptyFlux2LatentImage",
        "ModelSamplingAuraFlow",
        "ModelAttentionBackend",
        "XB_Sage_BlockSwap",
        "KSampler",
        "KSamplerAdvanced",
        "MossSpectrumKSampler",
        "LatentUpscaleBy",
        "VAEDecode",
        "SaveImage",
        "PreviewImage",
        "PrimitiveStringMultiline",
        "StringConcatenate",
        "easy cleanGpuUsed",
    }
)

PROBE_NODES = [
    "CheckpointLoaderSimple",
    "UNETLoader",
    "CLIPLoader",
    "VAELoader",
    "LoraLoader",
    "LoraLoaderModelOnly",
    "CLIPTextEncode",
    "ConditioningZeroOut",
    "FluxGuidance",
    "EmptyLatentImage",
    "EmptySD3LatentImage",
    "EmptyFlux2LatentImage",
    "ModelSamplingAuraFlow",
    "ModelAttentionBackend",
    "XB_Sage_BlockSwap",
    "KSampler",
    "KSamplerAdvanced",
    "MossSpectrumKSampler",
    "LatentUpscaleBy",
    "VAEDecode",
    "SaveImage",
    "easy cleanGpuUsed",
]

RECIPE_PROBES = [
    ("moss_2d", "MOSS 二次元 2.5D", [r"pornmaster.*moss", r"moss.*sft", r"moss"], "moss_image", [r"qwen3\.5|qwen3_5"], [r"flux2[-_]?vae"], "PornMaster_Moss_SFT_Turbo_V2 + qwen3.5_9b + flux2-vae"),
    ("moss_real", "MOSS 胶片写实", [r"moody[-_]?moss", r"moss"], "moss_image", [r"qwen3\.5|qwen3_5"], [r"flux2[-_]?vae"], "Moody-Moss-Mix-V6 + qwen3.5_9b + flux2-vae"),
    ("krea2", "Krea2 写实人像", [r"moody[-_]?krea", r"krea2", r"krea"], "krea2", [r"qwen3vl|qwen3[-_]?vl"], [r"qwen_image.*vae"], "krea2_raw / Moody-Krea-Mix + qwen3vl_4b + qwen_image_vae"),
    ("z_image", "Z-Image 极速出图", [r"z[-_]?image|moody[-_]?(real|desire|amateur|vivid|pro|wild)"], "lumina2", [r"qwen_3_4b|qwen3[-_]?4b|qwen_3_8b"], [r"(^|[/\\])ae\.safetensors$"], "z_image_turbo / Moody-Real + qwen_3_4b + ae.safetensors"),
    ("qwen_image", "Qwen-Image 2512", [r"qwen[-_]?image"], "qwen_image", [r"qwen_2\.5_vl|qwen2\.5.*vl"], [r"qwen_image.*vae"], "qwen_image_2512 + qwen_2.5_vl_7b + qwen_image_vae"),
    ("flux2_klein", "Flux.2 Klein 9B", [r"flux[-_.]?2[-_]?klein|klein[-_]?9b"], "flux2", [r"qwen_3_8b|qwen_3_4b"], [r"flux2[-_]?vae"], "flux-2-klein-9b + qwen_3_8b + flux2-vae"),
]


# ==============================================================================
# 2. Zero-Dependency RFC 6455 WebSocket Client (ws:// and wss://)
# ==============================================================================
class WSError(Exception):
    pass


class MiniWSClient:
    """Minimal, reliable RFC 6455 WebSocket client using only Python stdlib."""

    def __init__(self, url: str, timeout: float = 15.0) -> None:
        self.url = url
        self.timeout = timeout
        self.sock: Optional[socket.socket] = None
        self._send_lock = threading.Lock()
        self.closed = False
        self._buf = bytearray()

    def connect(self) -> None:
        parsed = urllib.parse.urlparse(self.url)
        scheme = parsed.scheme.lower()
        if scheme not in ("ws", "wss"):
            raise WSError(f"Unsupported WS scheme: {scheme}")
        host = parsed.hostname or "127.0.0.1"
        port = parsed.port or (443 if scheme == "wss" else 80)
        path = parsed.path or "/"
        if parsed.query:
            path += "?" + parsed.query

        raw_sock = socket.create_connection((host, port), timeout=self.timeout)
        if scheme == "wss":
            ctx = ssl.create_default_context()
            raw_sock = ctx.wrap_socket(raw_sock, server_hostname=host)
        raw_sock.settimeout(self.timeout)

        ws_key = base64.b64encode(secrets.token_bytes(16)).decode("ascii")
        host_hdr = f"{host}:{port}" if (port not in (80, 443)) else host
        req = (
            f"GET {path} HTTP/1.1\r\n"
            f"Host: {host_hdr}\r\n"
            f"Upgrade: websocket\r\n"
            f"Connection: Upgrade\r\n"
            f"Sec-WebSocket-Key: {ws_key}\r\n"
            f"Sec-WebSocket-Version: 13\r\n"
            f"User-Agent: ComfyParty-Worker/0.2\r\n\r\n"
        )
        raw_sock.sendall(req.encode("ascii"))

        buf = b""
        while b"\r\n\r\n" not in buf:
            chunk = raw_sock.recv(4096)
            if not chunk:
                raw_sock.close()
                raise WSError("Handshake closed unexpectedly")
            buf += chunk
            if len(buf) > 65536:
                raw_sock.close()
                raise WSError("Handshake headers too large")

        header_bytes, leftover = buf.split(b"\r\n\r\n", 1)
        lines = header_bytes.decode("latin1").split("\r\n")
        if not lines or " 101 " not in lines[0]:
            raw_sock.close()
            raise WSError(f"WebSocket upgrade failed: {lines[0] if lines else 'empty'}")

        expected = base64.b64encode(
            hashlib.sha1((ws_key + "258EAFA5-E914-47DA-95CA-C5AB0DC85B11").encode("ascii")).digest()
        ).decode("ascii")
        accept = ""
        for line in lines[1:]:
            if ":" in line:
                k, v = line.split(":", 1)
                if k.strip().lower() == "sec-websocket-accept":
                    accept = v.strip()
        if accept != expected:
            raw_sock.close()
            raise WSError("Invalid Sec-WebSocket-Accept header")

        self.sock = raw_sock
        self._buf = bytearray(leftover)
        self.closed = False

    def _recv_exact(self, n: int) -> bytes:
        assert self.sock is not None
        while len(self._buf) < n:
            chunk = self.sock.recv(max(4096, n - len(self._buf)))
            if not chunk:
                raise WSError("Socket EOF")
            self._buf.extend(chunk)
        out = bytes(self._buf[:n])
        del self._buf[:n]
        return out

    def _send_frame(self, opcode: int, payload: bytes) -> None:
        if self.closed or not self.sock:
            raise WSError("Socket closed")
        mask = secrets.token_bytes(4)
        length = len(payload)
        header = bytearray([0x80 | (opcode & 0x0F)])
        if length < 126:
            header.append(0x80 | length)
        elif length < 65536:
            header.append(0x80 | 126)
            header.extend(struct.pack("!H", length))
        else:
            header.append(0x80 | 127)
            header.extend(struct.pack("!Q", length))
        header.extend(mask)
        masked = bytes(b ^ mask[i & 3] for i, b in enumerate(payload))
        with self._send_lock:
            self.sock.sendall(bytes(header) + masked)

    def send_text(self, text: str) -> None:
        self._send_frame(0x1, text.encode("utf-8"))

    def send_json(self, obj: Any) -> None:
        self.send_text(json.dumps(obj, ensure_ascii=False))

    def send_pong(self, payload: bytes = b"") -> None:
        self._send_frame(0xA, payload[:125])

    def send_ping(self) -> None:
        self._send_frame(0x9, b"cp")

    def recv(self, timeout: Optional[float] = None) -> tuple[int, bytes]:
        assert self.sock is not None
        if timeout is not None:
            self.sock.settimeout(timeout)
        fragments: list[bytes] = []
        msg_opcode: Optional[int] = None

        while True:
            hdr = self._recv_exact(2)
            fin = (hdr[0] & 0x80) != 0
            opcode = hdr[0] & 0x0F
            masked = (hdr[1] & 0x80) != 0
            length = hdr[1] & 0x7F
            if length == 126:
                length = struct.unpack("!H", self._recv_exact(2))[0]
            elif length == 127:
                length = struct.unpack("!Q", self._recv_exact(8))[0]
            mask_key = self._recv_exact(4) if masked else b""
            payload = self._recv_exact(length) if length > 0 else b""
            if masked:
                payload = bytes(b ^ mask_key[i & 3] for i, b in enumerate(payload))

            if opcode == 0x8:
                self.closed = True
                return 0x8, payload
            if opcode == 0x9:
                try:
                    self.send_pong(payload)
                except Exception:
                    pass
                continue
            if opcode == 0xA:
                continue

            if opcode != 0x0:
                msg_opcode = opcode
            fragments.append(payload)
            if fin:
                return (msg_opcode or 0x1), b"".join(fragments)

    def close(self) -> None:
        self.closed = True
        if self.sock:
            try:
                self._send_frame(0x8, b"")
            except Exception:
                pass
            try:
                self.sock.close()
            except Exception:
                pass
            self.sock = None


# ==============================================================================
# 3. Local HTTP / GPU / ComfyUI / Ollama Helpers
# ==============================================================================
def _http_json(url: str, data: Any = None, timeout: float = 10.0, headers: Optional[dict[str, str]] = None) -> Any:
    raw = json.dumps(data).encode("utf-8") if data is not None else None
    hdrs = dict(headers or {})
    if raw is not None:
        hdrs.setdefault("Content-Type", "application/json")
    req = urllib.request.Request(url, data=raw, headers=hdrs, method="POST" if raw is not None else "GET")
    parsed = urllib.parse.urlparse(url)
    opener = (
        urllib.request.build_opener(urllib.request.ProxyHandler({}))
        if parsed.hostname in ("127.0.0.1", "localhost", "::1")
        else urllib.request.build_opener()
    )
    with opener.open(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8", errors="replace"))


def _http_bytes(url: str, data: Optional[bytes] = None, timeout: float = 30.0, headers: Optional[dict[str, str]] = None) -> bytes:
    req = urllib.request.Request(url, data=data, headers=headers or {}, method="POST" if data is not None else "GET")
    parsed = urllib.parse.urlparse(url)
    opener = (
        urllib.request.build_opener(urllib.request.ProxyHandler({}))
        if parsed.hostname in ("127.0.0.1", "localhost", "::1")
        else urllib.request.build_opener()
    )
    with opener.open(req, timeout=timeout) as resp:
        return resp.read()


def _clean_llm_output(text: str) -> str:
    text = re.sub(r"<think>.*?</think>", "", text, flags=re.S | re.I).strip()
    text = re.sub(r"^```[a-zA-Z0-9_-]*\s*", "", text)
    text = re.sub(r"\s*```$", "", text)
    return text.strip().strip('"').strip("'").strip()


def _filter_excluded(items: list[str], patterns: list[str]) -> list[str]:
    if not patterns:
        return items
    compiled = []
    for pat in patterns:
        p = pat.strip()
        if not p:
            continue
        try:
            compiled.append(re.compile(p, re.I))
        except re.error:
            compiled.append(re.compile(re.escape(p), re.I))
    if not compiled:
        return items
    return [x for x in items if not any(rx.search(x) for rx in compiled)]


def _recommended_max_loras(vram_total_gb: float) -> int:
    if vram_total_gb <= 0:
        return 8
    if vram_total_gb < 10.0:
        return 4
    if vram_total_gb < 16.0:
        return 12
    return 16


def probe_nvidia_smi() -> Optional[dict[str, Any]]:
    try:
        kwargs: dict[str, Any] = {"capture_output": True, "text": True, "timeout": 3}
        if os.name == "nt":
            kwargs["creationflags"] = 0x08000000
        p = subprocess.run(
            ["nvidia-smi", "--query-gpu=utilization.gpu,memory.free,memory.total", "--format=csv,noheader,nounits"],
            **kwargs,
        )
        if p.returncode != 0 or not p.stdout.strip():
            return None
        first = p.stdout.strip().splitlines()[0]
        parts = [x.strip() for x in first.split(",")]
        if len(parts) < 3:
            return None
        return {
            "gpu_util_pct": int(float(parts[0])),
            "vram_free_gb": round(float(parts[1]) / 1024.0, 2),
            "vram_total_gb": round(float(parts[2]) / 1024.0, 2),
        }
    except Exception:
        return None


def probe_comfy_vram(comfy_url: str) -> Optional[dict[str, Any]]:
    """Query ComfyUI /system_stats to compute effective free VRAM (excluding ComfyUI's own idle model cache)."""
    try:
        stats = _http_json(f"{comfy_url}/system_stats", timeout=4)
        devs = stats.get("devices") or []
        if not devs:
            return None
        d0 = devs[0]
        raw_name = str(d0.get("name") or "GPU")
        cleaned = re.sub(r"^cuda:\d+\s*", "", raw_name, flags=re.I).split(" : ")[0].strip()
        total = float(d0.get("vram_total", 0)) / (1024**3)
        raw_free = float(d0.get("vram_free", 0)) / (1024**3)
        torch_cached = float(d0.get("torch_vram_total", 0)) / (1024**3)
        eff_free = min(total, raw_free + torch_cached)
        return {
            "comfy_version": (stats.get("system") or {}).get("comfyui_version", ""),
            "gpu_name": cleaned or raw_name,
            "vram_total_gb": round(total, 1),
            "vram_raw_free_gb": round(raw_free, 2),
            "vram_free_gb": round(eff_free, 1),
            "torch_cached_gb": round(torch_cached, 2),
        }
    except Exception:
        return None


def probe_comfyui(
    comfy_url: str,
    exclude_loras: Optional[list[str]] = None,
    exclude_unets: Optional[list[str]] = None,
) -> dict[str, Any]:
    vinfo = probe_comfy_vram(comfy_url)
    if not vinfo:
        raise RuntimeError(f"无法连接本机 ComfyUI ({comfy_url})，请确认 ComfyUI 已启动")

    inventory: dict[str, Any] = {
        "checkpoints": [],
        "unets": [],
        "clips": [],
        "clip_types": [],
        "vaes": [],
        "loras": [],
        "nodes": [],
    }
    for ntype in PROBE_NODES:
        try:
            d = _http_json(f"{comfy_url}/object_info/{urllib.parse.quote(ntype)}", timeout=5)
            if ntype not in d:
                continue
            inventory["nodes"].append(ntype)
            req = (d[ntype].get("input") or {}).get("required") or {}
            if ntype == "CheckpointLoaderSimple" and "ckpt_name" in req:
                inventory["checkpoints"] = list(req["ckpt_name"][0])
            elif ntype == "UNETLoader" and "unet_name" in req:
                inventory["unets"] = list(req["unet_name"][0])
            elif ntype == "CLIPLoader":
                if "clip_name" in req:
                    inventory["clips"] = list(req["clip_name"][0])
                if "type" in req:
                    inventory["clip_types"] = list(req["type"][0])
            elif ntype == "VAELoader" and "vae_name" in req:
                inventory["vaes"] = list(req["vae_name"][0])
            elif ntype == "LoraLoader" and "lora_name" in req:
                inventory["loras"] = list(req["lora_name"][0])
        except Exception:
            continue

    excluded_loras_list: list[str] = []
    if exclude_loras:
        kept = _filter_excluded(inventory["loras"], exclude_loras)
        kept_set = set(kept)
        excluded_loras_list = [x for x in inventory["loras"] if x not in kept_set]
        inventory["loras"] = kept

    excluded_unets_count = 0
    if exclude_unets:
        before = len(inventory["unets"]) + len(inventory["checkpoints"])
        inventory["unets"] = _filter_excluded(inventory["unets"], exclude_unets)
        inventory["checkpoints"] = _filter_excluded(inventory["checkpoints"], exclude_unets)
        excluded_unets_count = before - (len(inventory["unets"]) + len(inventory["checkpoints"]))

    return {
        **vinfo,
        "excluded_count": len(excluded_loras_list) + excluded_unets_count,
        "excluded_loras": excluded_loras_list,
        "inventory": inventory,
    }


def summarize_local_recipes(inv: dict[str, Any]) -> list[dict[str, Any]]:
    clip_types = set(inv.get("clip_types") or [])
    out = []
    for rid, name, u_pats, ctype, c_pats, v_pats, hint in RECIPE_PROBES:
        u_hit = [x for x in (inv.get("unets") or []) if any(re.search(p, x, re.I) for p in u_pats)]
        c_hit = [x for x in (inv.get("clips") or []) if any(re.search(p, x, re.I) for p in c_pats)]
        v_hit = [x for x in (inv.get("vaes") or []) if any(re.search(p, x, re.I) for p in v_pats)]
        ct_ok = (ctype in clip_types) if clip_types else True
        ready = bool(u_hit and c_hit and v_hit and ct_ok)
        missing = []
        if not ct_ok:
            missing.append(f"CLIP类型 {ctype}")
        if not u_hit:
            missing.append("UNET")
        if not c_hit:
            missing.append("CLIP")
        if not v_hit:
            missing.append("VAE")
        out.append({"id": rid, "name": name, "ready": ready, "model_count": len(u_hit), "missing": missing, "hint": hint})
    ckpts = inv.get("checkpoints") or []
    out.append({
        "id": "sdxl",
        "name": "SDXL / Illustrious",
        "ready": len(ckpts) > 0,
        "model_count": len(ckpts),
        "missing": [] if ckpts else ["Checkpoint"],
        "hint": "任意 SDXL / Illustrious .safetensors",
    })
    return out


def probe_ollama(ollama_url: str) -> list[dict[str, Any]]:
    if not ollama_url:
        return []
    try:
        d = _http_json(f"{ollama_url}/api/tags", timeout=3)
        return [
            {"name": m["name"], "size_gb": round(float(m.get("size", 0)) / 1e9, 2)}
            for m in d.get("models", [])
            if m.get("name")
        ]
    except Exception:
        return []


def print_model_check_report(comfy_url: str, ollama_url: str) -> None:
    print(f"正在扫描本机 ComfyUI ({comfy_url}) ...")
    info = probe_comfyui(comfy_url)
    inv = info["inventory"]
    print(f"GPU: {info['gpu_name']} (有效可用 {info['vram_free_gb']} / {info['vram_total_gb']} GB) | ComfyUI {info['comfy_version']}")
    print(
        f"已扫描: Checkpoints={len(inv['checkpoints'])}, UNETs={len(inv['unets'])}, "
        f"CLIPs={len(inv['clips'])}, VAEs={len(inv['vaes'])}, LoRAs={len(inv['loras'])}\n"
    )
    for r in summarize_local_recipes(inv):
        if r["ready"]:
            print(f"  [OK]   {r['name']:18s} ({r['id']}) -> 已就绪！匹配 {r['model_count']} 个底模")
        else:
            print(f"  [MISS] {r['name']:18s} ({r['id']}) -> 缺: {', '.join(r['missing'])} | 参考: {r['hint']}")
    oll = probe_ollama(ollama_url)
    print(f"\n本地 Ollama ({ollama_url}): {'已就绪 ' + str([m['name'] for m in oll]) if oll else '未检测到（不影响纯生图共享）'}")


# ==============================================================================
# 4. Worker Agent Core (Supports Live Online / Offline Toggling!)
# ==============================================================================
class ComfyPartyWorker:
    def __init__(self, cfg: dict[str, Any], config_path: Optional[Path] = None) -> None:
        self.config_path = config_path or (Path(__file__).resolve().parent / "worker.local.json")
        self.logs: collections.deque[str] = collections.deque(maxlen=80)
        self._lock = threading.Lock()
        self.online_desired = False
        self.connected = False
        self.conn_status = "offline"  # offline | connecting | online | error
        self.last_error = ""
        self.jobs_completed = 0
        self.matched_recipes: list[str] = []
        self.local_recipe_status: list[dict[str, Any]] = []
        self.excluded_loras_list: list[str] = []

        self.paused = False
        self.busy_job = False
        self.busy_llm = False
        self.last_our_llm_ts = 0.0
        self.our_prompt_ids: set[str] = set()
        self.inventory: dict[str, Any] = {}
        self.gpu_name = "未扫描"
        self.vram_total_gb = 0.0
        self.vram_free_gb = 0.0
        self.gpu_util_pct: Optional[int] = None
        self.comfy_version = ""
        self.comfy_ok = False
        self.ollama_models: list[dict[str, Any]] = []
        self.ws: Optional[MiniWSClient] = None
        self.cancel_job_id: Optional[str] = None
        self._session_stop = threading.Event()
        self._session_thread: Optional[threading.Thread] = None

        self.apply_config(cfg)

    def log(self, msg: str) -> None:
        ts = time.strftime("%H:%M:%S")
        line = f"[{ts}] {msg}"
        self.logs.append(line)
        print(line, flush=True)

    def apply_config(self, cfg: dict[str, Any]) -> None:
        raw_hub = str(cfg.get("hub") or "http://127.0.0.1:18288").strip().rstrip("/")
        self.hub_raw = raw_hub
        if raw_hub.startswith("ws://"):
            self.hub_ws = raw_hub
            self.hub_http = "http://" + raw_hub[5:]
        elif raw_hub.startswith("wss://"):
            self.hub_ws = raw_hub
            self.hub_http = "https://" + raw_hub[6:]
        elif raw_hub.startswith("https://"):
            self.hub_http = raw_hub
            self.hub_ws = "wss://" + raw_hub[8:]
        elif raw_hub.startswith("http://"):
            self.hub_http = raw_hub
            self.hub_ws = "ws://" + raw_hub[7:]
        else:
            self.hub_http = "http://" + raw_hub
            self.hub_ws = "ws://" + raw_hub
        if not self.hub_ws.endswith("/ws/worker"):
            self.hub_ws = self.hub_ws + "/ws/worker"

        self.worker_key = str(cfg.get("key") or "").strip()
        self.name = str(cfg.get("name") or socket.gethostname()).strip() or socket.gethostname()
        self.owner_name = str(cfg.get("owner_name") or "").strip()
        self.comfy_url = str(cfg.get("comfy_url") or "http://127.0.0.1:8188").strip().rstrip("/")
        self.no_ollama = bool(cfg.get("no_ollama", False))
        self.ollama_url_cfg = str(cfg.get("ollama_url") or "http://127.0.0.1:11434").strip().rstrip("/")
        self.ollama_url = "" if self.no_ollama else self.ollama_url_cfg
        self.allow_nsfw = bool(cfg.get("allow_nsfw", False))
        self.owner_guard = bool(cfg.get("owner_guard", True))
        self.max_gpu_util = max(20, min(100, int(cfg.get("max_gpu_util", 65) or 65)))
        self.min_free_vram_gb = max(0.5, min(20.0, float(cfg.get("min_free_vram_gb", 2.5) or 2.5)))
        self.max_loras_override = max(0, min(16, int(cfg.get("max_loras", 0) or 0)))
        self.max_loras = self.max_loras_override or _recommended_max_loras(self.vram_total_gb)
        self.allowed_recipes = [str(x).strip() for x in (cfg.get("allowed_recipes") or []) if str(x).strip()]
        self.exclude_loras = [str(x).strip() for x in (cfg.get("exclude_loras") or []) if str(x).strip()]
        self.exclude_unets = [str(x).strip() for x in (cfg.get("exclude_unets") or []) if str(x).strip()]
        self.recent_hubs = [str(x).strip().rstrip("/") for x in (cfg.get("recent_hubs") or []) if str(x).strip()]
        if self.hub_raw and self.hub_raw not in self.recent_hubs and self.hub_raw != "http://127.0.0.1:18288":
            self.recent_hubs.insert(0, self.hub_raw)
        self.recent_hubs = self.recent_hubs[:6]
        self.excluded_count = 0

    def get_hub_presets(self) -> list[dict[str, str]]:
        presets: list[dict[str, str]] = []
        seen: set[str] = set()
        if DEFAULT_HUB_URL:
            u = DEFAULT_HUB_URL.rstrip("/")
            presets.append({"label": f"🌐 {DEFAULT_HUB_LABEL or '官方公网中转站'}（默认 · 无需本机公网 IP）", "url": u})
            seen.add(u)
        for u in self.recent_hubs:
            if u not in seen:
                presets.append({"label": f"🕒 最近使用 · {u}", "url": u})
                seen.add(u)
        local_u = "http://127.0.0.1:18288"
        if local_u not in seen:
            presets.append({"label": "🧪 本机开发测试站 (127.0.0.1:18288)", "url": local_u})
            seen.add(local_u)
        return presets

    def export_config(self) -> dict[str, Any]:
        return {
            "hub": self.hub_raw,
            "key": self.worker_key,
            "name": self.name,
            "comfy_url": self.comfy_url,
            "ollama_url": self.ollama_url_cfg,
            "no_ollama": self.no_ollama,
            "allow_nsfw": self.allow_nsfw,
            "owner_guard": self.owner_guard,
            "max_gpu_util": self.max_gpu_util,
            "min_free_vram_gb": self.min_free_vram_gb,
            "max_loras": self.max_loras_override,
            "allowed_recipes": self.allowed_recipes,
            "exclude_loras": self.exclude_loras,
            "exclude_unets": self.exclude_unets,
            "recent_hubs": self.recent_hubs,
        }

    def save_config(self) -> None:
        self.config_path.parent.mkdir(parents=True, exist_ok=True)
        self.config_path.write_text(
            json.dumps(self.export_config(), ensure_ascii=False, indent=2), encoding="utf-8"
        )

    def refresh_capabilities(self) -> None:
        try:
            info = probe_comfyui(self.comfy_url, exclude_loras=self.exclude_loras, exclude_unets=self.exclude_unets)
            self.comfy_ok = True
            self.comfy_version = info["comfy_version"]
            self.gpu_name = info["gpu_name"]
            self.vram_total_gb = info["vram_total_gb"]
            self.vram_free_gb = info["vram_free_gb"]
            self.excluded_count = int(info.get("excluded_count", 0))
            self.excluded_loras_list = list(info.get("excluded_loras") or [])
            self.max_loras = (
                self.max_loras_override if self.max_loras_override > 0 else _recommended_max_loras(self.vram_total_gb)
            )
            self.inventory = info["inventory"]
            self.local_recipe_status = summarize_local_recipes(self.inventory)
        except Exception as exc:
            self.comfy_ok = False
            raise exc
        self.ollama_models = probe_ollama(self.ollama_url)

    def check_owner_busy(self) -> tuple[bool, str, Optional[int]]:
        nv = probe_nvidia_smi()
        util = nv["gpu_util_pct"] if nv else None
        self.gpu_util_pct = util

        # Compute true effective free VRAM (ComfyUI's own idle model cache is NOT an external app!)
        vinfo = probe_comfy_vram(self.comfy_url)
        if vinfo:
            self.vram_free_gb = vinfo["vram_free_gb"]
            self.vram_total_gb = vinfo["vram_total_gb"]
        elif nv:
            self.vram_free_gb = nv["vram_free_gb"]
            self.vram_total_gb = nv["vram_total_gb"]

        if not self.owner_guard:
            return False, "", util

        # 1) Check ComfyUI local queue for owner's own jobs
        try:
            q = _http_json(f"{self.comfy_url}/queue", timeout=4)
            for item in (q.get("queue_running") or []) + (q.get("queue_pending") or []):
                pid = item[1] if isinstance(item, list) and len(item) > 1 else ""
                if pid and pid not in self.our_prompt_ids:
                    return True, "主人正在本机 ComfyUI 生图", util
        except Exception:
            pass

        # 2) Check external GPU utilization or external VRAM consumption (games / 3D apps)
        in_our_work = self.busy_job or self.busy_llm or (time.time() - self.last_our_llm_ts < 70.0)
        if not in_our_work:
            if util is not None and util >= self.max_gpu_util:
                return True, f"主人正在使用显卡（GPU 占用 {util}%）", util
            if vinfo and vinfo["vram_free_gb"] < self.min_free_vram_gb:
                return True, f"外部程序占用了显存（可用仅剩 {vinfo['vram_free_gb']} GB）", util
        return False, "", util

    def current_state(self) -> tuple[str, str, Optional[int]]:
        if not self.connected:
            return "offline", self.last_error or "尚未上线", self.gpu_util_pct
        if self.paused:
            return "paused", "主人已手动暂停接单", self.gpu_util_pct
        busy_owner, reason, util = self.check_owner_busy()
        if busy_owner and not self.busy_job:
            return "busy_owner", reason, util
        if self.busy_job:
            return "busy_job", "正在执行共享生图任务", util
        return "idle", "", util

    def get_ui_state(self) -> dict[str, Any]:
        st, reason, util = self.current_state()
        return {
            "online_desired": self.online_desired,
            "connected": self.connected,
            "conn_status": self.conn_status,
            "state": st,
            "state_reason": reason,
            "paused": self.paused,
            "last_error": self.last_error,
            "comfy_ok": self.comfy_ok,
            "comfy_version": self.comfy_version,
            "gpu_name": self.gpu_name,
            "vram_total_gb": self.vram_total_gb,
            "vram_free_gb": self.vram_free_gb,
            "gpu_util_pct": util,
            "max_loras": self.max_loras,
            "excluded_count": self.excluded_count,
            "excluded_loras": self.excluded_loras_list[:300],
            "shared_loras_count": len(self.inventory.get("loras") or []),
            "shared_loras": (self.inventory.get("loras") or [])[:300],
            "ollama_models": self.ollama_models,
            "recipes": self.local_recipe_status,
            "matched_recipes": self.matched_recipes,
            "jobs_completed": self.jobs_completed,
            "hub_presets": self.get_hub_presets(),
            "config": self.export_config(),
            "config_path": str(self.config_path),
            "logs": list(self.logs),
        }

    def start_online(self) -> None:
        with self._lock:
            if self._session_thread and self._session_thread.is_alive():
                return
            self.online_desired = True
            self.last_error = ""
            self.conn_status = "connecting"
            self._session_stop.clear()
            self._session_thread = threading.Thread(target=self._run_session_loop, daemon=True)
            self._session_thread.start()

    def stop_online(self) -> None:
        with self._lock:
            self.online_desired = False
            self._session_stop.set()
            ws = self.ws
            t = self._session_thread
        if ws:
            ws.close()
        if t and t.is_alive():
            t.join(timeout=3.0)
        self.connected = False
        self.conn_status = "offline"
        self.log("已一键下线，断开中转站连接")

    def set_paused(self, paused: bool) -> None:
        self.paused = bool(paused)
        self.log("已手动暂停接单" if self.paused else "已恢复接单")
        if self.ws and not self.ws.closed:
            try:
                st, reason, util = self.current_state()
                self.ws.send_json({"type": "heartbeat", "state": st, "state_reason": reason, "vram_free_gb": self.vram_free_gb, "gpu_util_pct": util})
            except Exception:
                pass

    def audit_workflow_locally(self, workflow: dict[str, Any], job_id: str) -> dict[str, Any]:
        if not isinstance(workflow, dict) or not workflow or len(workflow) > 48:
            raise ValueError("工作流结构异常或节点数量超限")

        safe_jid = re.sub(r"[^a-zA-Z0-9_-]", "", job_id)[:40] or "job"
        inv_sets = {
            "ckpt_name": set(self.inventory.get("checkpoints") or []),
            "unet_name": set(self.inventory.get("unets") or []),
            "clip_name": set(self.inventory.get("clips") or []),
            "vae_name": set(self.inventory.get("vaes") or []),
            "lora_name": set(self.inventory.get("loras") or []),
        }

        cleaned = json.loads(json.dumps(workflow))
        lora_count = 0
        for nid, node in cleaned.items():
            if not isinstance(node, dict):
                raise ValueError(f"非法节点 #{nid}")
            ct = str(node.get("class_type") or "")
            if ct not in SAFE_NODE_WHITELIST:
                raise ValueError(f"本地安全策略拦截非白名单节点：{ct}")
            if ct in ("LoraLoader", "LoraLoaderModelOnly"):
                lora_count += 1
                if lora_count > self.max_loras:
                    raise ValueError(f"本机显存保护拦截：LoRA 数量 ({lora_count}) 超过上限 ({self.max_loras})")
            inputs = node.get("inputs") or {}
            if not isinstance(inputs, dict):
                raise ValueError(f"节点 #{nid} inputs 格式错误")

            for field_name, allowed_set in inv_sets.items():
                if field_name in inputs and isinstance(inputs[field_name], str):
                    val = inputs[field_name]
                    if ".." in val or val.startswith(("/", "\\")) or ":" in val:
                        raise ValueError(f"本地安全策略拦截非法路径：{field_name}={val}")
                    if field_name == "lora_name" and self.exclude_loras and not _filter_excluded([val], self.exclude_loras):
                        raise ValueError(f"本地隐私策略拦截私密 LoRA：{val}")
                    if field_name in ("unet_name", "ckpt_name") and self.exclude_unets and not _filter_excluded([val], self.exclude_unets):
                        raise ValueError(f"本地隐私策略拦截私密底模：{val}")
                    if allowed_set and val not in allowed_set:
                        raise ValueError(f"本机未找到所请求模型：{val}")

            if ct == "SaveImage":
                inputs["filename_prefix"] = f"ComfyParty/{safe_jid}"

        return cleaned

    def handle_llm_request(self, ws: MiniWSClient, msg: dict[str, Any]) -> None:
        req_id = str(msg.get("req_id") or "")
        payload = msg.get("payload") or {}
        if not self.ollama_url:
            ws.send_json({"type": "llm_result", "req_id": req_id, "ok": False, "error": "本节点未开启 Ollama"})
            return
        st, reason, _ = self.current_state()
        if st in ("paused", "busy_owner"):
            ws.send_json({"type": "llm_result", "req_id": req_id, "ok": False, "error": f"节点避让中：{reason}"})
            return
        self.busy_llm = True
        self.last_our_llm_ts = time.time()
        try:
            req_body = {
                "model": payload.get("model") or (self.ollama_models[0]["name"] if self.ollama_models else ""),
                "stream": False,
                "keep_alive": payload.get("keep_alive", 0),
                "options": {
                    "temperature": float(payload.get("temperature", 0.78)),
                    "num_predict": int(payload.get("num_predict", 340)),
                    "num_ctx": 2048,
                },
                "messages": payload.get("messages") or [],
            }
            if payload.get("seed") is not None:
                req_body["options"]["seed"] = int(payload["seed"])
            resp = _http_json(f"{self.ollama_url}/api/chat", data=req_body, timeout=110)
            txt = _clean_llm_output((resp.get("message") or {}).get("content", ""))
            if payload.get("keep_alive", 0) == 0:
                self.last_our_llm_ts = 0.0
            ws.send_json({"type": "llm_result", "req_id": req_id, "ok": True, "text": txt})
        except Exception as exc:
            ws.send_json({"type": "llm_result", "req_id": req_id, "ok": False, "error": f"本地 Ollama 异常：{exc}"})
        finally:
            self.busy_llm = False

    def handle_job_submit(self, ws: MiniWSClient, msg: dict[str, Any]) -> None:
        job_id = str(msg.get("job_id") or "")
        upload_token = str(msg.get("upload_token") or "")
        timeout_sec = int(msg.get("timeout_sec") or 240)
        workflow_raw = msg.get("workflow") or {}

        self.busy_job = True
        self.cancel_job_id = None
        comfy_ws: Optional[MiniWSClient] = None
        pid = ""
        try:
            safe_wf = self.audit_workflow_locally(workflow_raw, job_id)
            busy_owner, reason, _ = self.check_owner_busy()
            if self.paused:
                raise RuntimeError("节点已暂停接单")
            if busy_owner:
                raise RuntimeError(f"主人优先让路：{reason}")

            client_id = "cp_" + secrets.token_hex(6)
            comfy_ws_url = self.comfy_url.replace("http://", "ws://").replace("https://", "wss://") + f"/ws?clientId={client_id}"
            try:
                comfy_ws = MiniWSClient(comfy_ws_url, timeout=6)
                comfy_ws.connect()
            except Exception:
                comfy_ws = None

            self.log(f"开始渲染共享任务 {job_id} ({msg.get('recipe_id', '')})")
            ws.send_json({"type": "job_progress", "job_id": job_id, "stage": "已提交本机 ComfyUI，加载模型…", "percent": 5})
            resp = _http_json(f"{self.comfy_url}/prompt", data={"prompt": safe_wf, "client_id": client_id}, timeout=20)
            pid = str(resp.get("prompt_id") or "")
            if not pid:
                raise RuntimeError(f"ComfyUI 拒绝了工作流：{resp}")
            self.our_prompt_ids.add(pid)

            t0 = time.time()
            last_hist_check = 0.0
            finished_entry = None
            while time.time() - t0 < timeout_sec:
                if self.cancel_job_id == job_id or self._session_stop.is_set():
                    try:
                        _http_json(f"{self.comfy_url}/interrupt", data={}, timeout=4)
                    except Exception:
                        pass
                    raise RuntimeError("任务已被取消")

                if comfy_ws and not comfy_ws.closed:
                    try:
                        op, raw = comfy_ws.recv(timeout=1.0)
                        if op == 0x1:
                            ev = json.loads(raw.decode("utf-8", errors="ignore"))
                            etype = ev.get("type")
                            edata = ev.get("data") or {}
                            if etype == "progress" and (not edata.get("prompt_id") or edata.get("prompt_id") == pid):
                                val = int(edata.get("value", 0))
                                mx = max(1, int(edata.get("max", 1)))
                                pct = min(94, max(8, int(val * 86 / mx) + 8))
                                ws.send_json(
                                    {
                                        "type": "job_progress",
                                        "job_id": job_id,
                                        "stage": f"采样出图中 ({val}/{mx} 步)…",
                                        "step": val,
                                        "max_steps": mx,
                                        "percent": pct,
                                    }
                                )
                            elif etype == "executing" and edata.get("prompt_id") == pid:
                                if edata.get("node") is None:
                                    last_hist_check = 0.0
                            elif etype == "execution_error" and edata.get("prompt_id") == pid:
                                raise RuntimeError(str(edata.get("exception_message") or "ComfyUI 执行出错"))
                    except socket.timeout:
                        pass
                    except WSError:
                        comfy_ws = None
                else:
                    time.sleep(1.0)

                if time.time() - last_hist_check >= 1.5:
                    last_hist_check = time.time()
                    hist = _http_json(f"{self.comfy_url}/history/{pid}", timeout=8)
                    if pid in hist:
                        finished_entry = hist[pid]
                        break

            if not finished_entry:
                raise RuntimeError(f"本机 ComfyUI 执行超时（>{timeout_sec}s）")

            st_obj = finished_entry.get("status") or {}
            if st_obj.get("status_str") == "error":
                raise RuntimeError(f"ComfyUI 报错：{st_obj.get('messages')}")

            ws.send_json({"type": "job_progress", "job_id": job_id, "stage": "正在回传成品图到中转站…", "percent": 96})
            out_images: list[tuple[str, bytes]] = []
            for nout in (finished_entry.get("outputs") or {}).values():
                for img in nout.get("images") or []:
                    fn = img["filename"]
                    sub = img.get("subfolder", "")
                    itype = img.get("type", "output")
                    q = urllib.parse.urlencode({"filename": fn, "subfolder": sub, "type": itype})
                    raw_img = _http_bytes(f"{self.comfy_url}/view?{q}", timeout=25)
                    out_images.append((fn, raw_img))

            if not out_images:
                raise RuntimeError("ComfyUI 已完成但未产出图片")

            fallback_b64: list[str] = []
            upload_url = f"{self.hub_http}/api/worker/upload/{urllib.parse.quote(job_id)}"
            for _, raw_img in out_images:
                try:
                    _http_bytes(
                        upload_url,
                        data=raw_img,
                        timeout=45,
                        headers={"X-Upload-Token": upload_token, "Content-Type": "image/png"},
                    )
                except Exception:
                    fallback_b64.append(base64.b64encode(raw_img).decode("ascii"))

            ws.send_json({"type": "job_result", "job_id": job_id, "ok": True, "images_b64": fallback_b64})
            self.jobs_completed += 1
            self.log(f"任务 {job_id} 出图完成 ({round(time.time() - t0, 1)}s)")
        except Exception as exc:
            self.log(f"任务 {job_id} 失败: {exc}")
            try:
                ws.send_json({"type": "job_result", "job_id": job_id, "ok": False, "error": str(exc)})
            except Exception:
                pass
        finally:
            if comfy_ws:
                comfy_ws.close()
            if pid:
                self.our_prompt_ids.discard(pid)
            self.busy_job = False

    def _heartbeat_loop(self, ws: MiniWSClient, stop_hb: threading.Event) -> None:
        ticks = 0
        while not stop_hb.wait(5.0):
            ticks += 1
            try:
                st, reason, util = self.current_state()
                payload: dict[str, Any] = {
                    "type": "heartbeat",
                    "state": st,
                    "state_reason": reason,
                    "vram_free_gb": self.vram_free_gb,
                    "gpu_util_pct": util,
                }
                if ticks % 24 == 0 and not self.busy_job:
                    try:
                        self.refresh_capabilities()
                        payload["inventory"] = self.inventory
                        payload["ollama_models"] = self.ollama_models
                    except Exception:
                        pass
                ws.send_json(payload)
            except Exception:
                break

    def _run_session_loop(self) -> None:
        backoff = 3
        self.log(f"准备上线节点「{self.name}」→ {self.hub_ws}")
        while not self._session_stop.is_set():
            ws: Optional[MiniWSClient] = None
            stop_hb = threading.Event()
            try:
                self.conn_status = "connecting"
                self.refresh_capabilities()
                st_init = "paused" if self.paused else ("busy_owner" if self.check_owner_busy()[0] else "idle")
                self.log(
                    f"扫描完成: {self.gpu_name} (可用 {self.vram_free_gb}/{self.vram_total_gb}G, LoRA上限={self.max_loras}), "
                    f"LoRA={len(self.inventory['loras'])} (隐私屏蔽 {self.excluded_count} 个), Ollama={len(self.ollama_models)}"
                )

                ws = MiniWSClient(self.hub_ws, timeout=20)
                ws.connect()
                self.ws = ws
                ws.send_json(
                    {
                        "type": "hello",
                        "worker_key": self.worker_key,
                        "name": self.name,
                        "owner_name": self.owner_name,
                        "gpu_name": self.gpu_name,
                        "vram_total_gb": self.vram_total_gb,
                        "vram_free_gb": self.vram_free_gb,
                        "gpu_util_pct": self.gpu_util_pct,
                        "comfy_version": self.comfy_version,
                        "allow_nsfw": self.allow_nsfw,
                        "owner_guard": self.owner_guard,
                        "max_loras": self.max_loras,
                        "state": st_init,
                        "state_reason": "",
                        "allowed_recipes": self.allowed_recipes,
                        "inventory": self.inventory,
                        "ollama_models": self.ollama_models,
                    }
                )

                hb_thread = threading.Thread(target=self._heartbeat_loop, args=(ws, stop_hb), daemon=True)
                hb_thread.start()
                backoff = 3

                while not self._session_stop.is_set():
                    try:
                        op, raw = ws.recv(timeout=25.0)
                    except socket.timeout:
                        ws.send_ping()
                        continue
                    if op == 0x8:
                        self.log("Hub 关闭了连接")
                        break
                    if op != 0x1:
                        continue
                    msg = json.loads(raw.decode("utf-8", errors="ignore"))
                    mtype = msg.get("type")
                    if mtype == "welcome":
                        self.connected = True
                        self.conn_status = "online"
                        self.last_error = ""
                        self.matched_recipes = list(msg.get("matched_recipes") or [])
                        self.log(f"上线成功！{msg.get('message', '')} -> {self.matched_recipes}")
                    elif mtype == "error":
                        self.last_error = str(msg.get("error") or "认证失败")
                        self.conn_status = "error"
                        self.log(f"Hub 拒绝接入：{self.last_error}")
                        self._session_stop.set()
                        self.online_desired = False
                        break
                    elif mtype == "job_submit":
                        threading.Thread(target=self.handle_job_submit, args=(ws, msg), daemon=True).start()
                    elif mtype == "job_cancel":
                        self.cancel_job_id = str(msg.get("job_id") or "")
                    elif mtype == "llm_request":
                        threading.Thread(target=self.handle_llm_request, args=(ws, msg), daemon=True).start()
                    elif mtype == "control":
                        act = msg.get("action")
                        if act == "pause":
                            self.paused = True
                            self.log("收到远程指令：已暂停接单")
                        elif act == "resume":
                            self.paused = False
                            self.log("收到远程指令：已恢复接单")
                        elif act == "toggle_nsfw":
                            self.allow_nsfw = bool(msg.get("value"))
                            self.log(f"收到远程指令：allow_nsfw={self.allow_nsfw}")
            except Exception as exc:
                if not self._session_stop.is_set():
                    self.last_error = str(exc)
                    self.conn_status = "error"
                    self.log(f"连接/探测异常：{exc}，{backoff} 秒后重试…")
            finally:
                stop_hb.set()
                self.connected = False
                if ws:
                    ws.close()
                self.ws = None

            if not self._session_stop.is_set():
                self._session_stop.wait(backoff)
                backoff = min(30, backoff + 3)

        self.connected = False
        if self.conn_status != "error":
            self.conn_status = "offline"


# ==============================================================================
# 5. Built-in Zero-Dependency Local Web Control Panel (127.0.0.1 only!)
# ==============================================================================
LOCAL_UI_HTML = r"""<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>ComfyParty 贡献端控制台</title>
<script>
(function(){
  var m = localStorage.getItem('cpw-theme') || 'auto';
  var dk = window.matchMedia && window.matchMedia('(prefers-color-scheme: dark)').matches;
  document.documentElement.dataset.theme = m === 'auto' ? (dk ? 'dark' : 'light') : m;
})();
</script>
<style>
:root{
  --bg:#eef2f8;--b1:rgba(99,132,255,.24);--b2:rgba(236,130,214,.20);--b3:rgba(56,198,212,.18);
  --glass:rgba(255,255,255,.70);--glass-s:rgba(255,255,255,.88);--border:rgba(255,255,255,.78);
  --shadow:0 12px 32px -12px rgba(24,39,75,.14),inset 0 1px 0 rgba(255,255,255,.9);
  --ink:#141926;--dim:#54607a;--faint:#7d89a3;--hair:rgba(20,25,38,.09);--fill:rgba(20,25,38,.045);--fill2:rgba(20,25,38,.085);
  --accent:#4c6ef5;--accent-s:rgba(76,110,245,.14);--good:#12b886;--good-s:rgba(18,184,134,.15);
  --warn:#e67700;--warn-s:rgba(230,119,0,.15);--bad:#e03131;--bad-s:rgba(224,49,49,.15);
}
html[data-theme="dark"]{
  --bg:#0c101b;--b1:rgba(76,110,245,.24);--b2:rgba(190,75,219,.18);--b3:rgba(21,170,191,.16);
  --glass:rgba(22,28,45,.66);--glass-s:rgba(24,31,50,.90);--border:rgba(255,255,255,.11);
  --shadow:0 14px 36px -14px rgba(0,0,0,.55),inset 0 1px 0 rgba(255,255,255,.08);
  --ink:#eef2ff;--dim:#9aa7c4;--faint:#6f7c99;--hair:rgba(255,255,255,.10);--fill:rgba(255,255,255,.055);--fill2:rgba(255,255,255,.10);
  --accent:#6c8cff;--accent-s:rgba(108,140,255,.18);--good:#20c997;--good-s:rgba(32,201,151,.16);
  --warn:#ffa94d;--warn-s:rgba(255,169,77,.16);--bad:#ff6b6b;--bad-s:rgba(255,107,107,.16);
}
*,*::before,*::after{box-sizing:border-box}
html,body{margin:0;padding:0;min-height:100vh;overflow-x:hidden;font:14px/1.5 -apple-system,BlinkMacSystemFont,"PingFang SC","Microsoft YaHei UI",sans-serif;color:var(--ink);background:var(--bg)}
body{padding:16px}
body::before{content:"";position:fixed;inset:0;z-index:-1;pointer-events:none;background:radial-gradient(620px 500px at 12% 10%,var(--b1),transparent 68%),radial-gradient(560px 460px at 88% 16%,var(--b2),transparent 66%),radial-gradient(620px 520px at 56% 92%,var(--b3),transparent 70%)}
.wrap{max-width:1180px;margin:0 auto;display:flex;flex-direction:column;gap:14px;min-width:0}
.glass{background:var(--glass);backdrop-filter:blur(22px) saturate(160%);-webkit-backdrop-filter:blur(22px) saturate(160%);border:1px solid var(--border);box-shadow:var(--shadow);border-radius:18px;min-width:0}
.top{padding:11px 16px;display:flex;align-items:center;justify-content:space-between;gap:10px;flex-wrap:wrap}
.row{display:flex;align-items:center;gap:8px;flex-wrap:wrap;min-width:0}
.brand-mark{width:34px;height:34px;border-radius:11px;display:grid;place-items:center;background:linear-gradient(135deg,var(--accent),#a855f7);color:#fff;font-weight:700;flex-shrink:0}
h1{font-size:15px;margin:0;white-space:nowrap}
h2{font-size:13px;margin:0;white-space:nowrap}
.grid{display:grid;grid-template-columns:minmax(0,1.06fr) minmax(0,1fr);gap:14px;align-items:start}
.col{display:flex;flex-direction:column;gap:14px;min-width:0}
.card{padding:16px;min-width:0;transition:border-color .15s,box-shadow .15s}
.card.drop-over{border-color:var(--accent);box-shadow:0 0 0 2px var(--accent-s),var(--shadow)}
.head{display:flex;align-items:center;justify-content:space-between;gap:8px;margin-bottom:12px;flex-wrap:wrap;min-width:0}
.chip{display:inline-flex;align-items:center;gap:6px;padding:4px 10px;border-radius:999px;font-size:12px;font-weight:600;background:var(--fill);color:var(--dim);border:1px solid var(--hair);max-width:100%;min-width:0;overflow:hidden;white-space:nowrap}
.chip > span{overflow:hidden;text-overflow:ellipsis;min-width:0}
.chip.good{background:var(--good-s);color:var(--good);border-color:transparent}
.chip.warn{background:var(--warn-s);color:var(--warn);border-color:transparent}
.chip.bad{background:var(--bad-s);color:var(--bad);border-color:transparent}
.chip.accent{background:var(--accent-s);color:var(--accent);border-color:transparent}
.dot{width:7px;height:7px;border-radius:50%;background:currentColor;flex-shrink:0}
.btn{appearance:none;border:1px solid var(--hair);background:var(--fill);color:var(--ink);font:inherit;font-size:13px;font-weight:600;padding:7px 13px;min-height:36px;border-radius:12px;cursor:pointer;display:inline-flex;align-items:center;justify-content:center;gap:6px;white-space:nowrap;flex-shrink:0}
.btn:hover:not(:disabled){background:var(--fill2)} .btn:disabled{opacity:.45;cursor:not-allowed}
.btn.primary{background:var(--accent);color:#fff;border-color:transparent}
.btn.good{background:var(--good);color:#fff;border-color:transparent}
.btn.warn{background:var(--warn);color:#fff;border-color:transparent}
.btn.danger{background:var(--bad-s);color:var(--bad);border-color:rgba(224,49,49,.25)}
.btn.sm{font-size:12px;padding:5px 10px;min-height:31px;border-radius:10px}
.btn.xs{font-size:11px;padding:3px 8px;min-height:25px;border-radius:8px}
.fgrid{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:10px}
.field{display:flex;flex-direction:column;gap:5px;min-width:0}
.field.full{grid-column:1/-1}
.field label{font-size:12px;font-weight:600;color:var(--dim);white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.input-group{display:flex;gap:6px;align-items:center;min-width:0}
.input-group input{flex:1;min-width:0}
input[type="text"],input[type="password"],input[type="number"],select{width:100%;max-width:100%;min-width:0;font:inherit;font-size:13px;color:var(--ink);background:var(--fill);border:1px solid var(--hair);border-radius:11px;padding:8px 10px;outline:none}
select{overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
input:focus,select:focus{border-color:var(--accent);background:var(--glass-s)}
select option{background:var(--bg);color:var(--ink)}
.specs{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:8px;margin-bottom:12px}
.spec{padding:9px 11px;border-radius:12px;background:var(--fill);border:1px solid var(--hair);min-width:0}
.spec .k{font-size:11px;color:var(--faint);white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.spec .v{font-size:13px;font-weight:700;margin-top:2px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.mono{font-family:ui-monospace,Consolas,monospace;font-variant-numeric:tabular-nums}
.rec-grid{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:8px}
.rec-item{display:grid;grid-template-columns:minmax(0,1fr) auto;align-items:center;gap:8px;padding:9px 11px;border-radius:12px;background:var(--fill);border:1px solid var(--hair);font-size:12px;cursor:pointer;min-width:0}
.rec-item .rname{display:flex;align-items:center;gap:7px;min-width:0;overflow:hidden}
.rec-item .rname strong{overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.rec-item .rcnt{font-size:11px;color:var(--faint);white-space:nowrap}
.rec-item.miss{opacity:.48;cursor:default}
.seg{display:inline-flex;padding:3px;border-radius:11px;background:var(--fill);border:1px solid var(--hair);gap:2px}
.seg button{appearance:none;border:none;background:transparent;color:var(--dim);font:inherit;font-size:12px;font-weight:600;padding:4px 10px;border-radius:8px;cursor:pointer;white-space:nowrap}
.seg button.active{background:var(--glass-s);color:var(--ink);box-shadow:0 1px 3px rgba(0,0,0,.08)}
.kw-tags{display:flex;flex-wrap:wrap;gap:6px;margin-top:8px}
.kw-tag{display:inline-flex;align-items:center;gap:5px;padding:3px 9px;border-radius:999px;font-size:11px;font-weight:600;background:var(--warn-s);color:var(--warn)}
.kw-tag button{border:none;background:none;color:inherit;cursor:pointer;padding:0;font-weight:700;line-height:1}
.lora-box{margin-top:10px;max-height:185px;overflow-y:auto;border:1px solid var(--hair);border-radius:12px;background:var(--fill)}
.lora-item{display:grid;grid-template-columns:minmax(0,1fr) auto;align-items:center;gap:8px;padding:7px 10px;border-bottom:1px solid var(--hair);font-size:12px}
.lora-item:last-child{border-bottom:none}
.lora-item .lname{overflow:hidden;text-overflow:ellipsis;white-space:nowrap;color:var(--ink)}
.lora-empty{padding:18px;text-align:center;font-size:12px;color:var(--faint)}
details.fold{padding:0;overflow:hidden}
details.fold > summary{list-style:none;cursor:pointer;padding:13px 16px;display:flex;align-items:center;justify-content:space-between;font-size:13px;font-weight:700;user-select:none}
details.fold > summary::-webkit-details-marker{display:none}
details.fold > summary::after{content:"▸";color:var(--faint);transition:transform .15s}
details.fold[open] > summary::after{transform:rotate(90deg)}
details.fold .fbody{padding:12px 16px 14px;border-top:1px solid var(--hair)}
.logs{height:185px;overflow-y:auto;background:var(--fill2);border:1px solid var(--hair);border-radius:12px;padding:10px;font:11px/1.55 ui-monospace,Consolas,monospace;color:var(--dim);white-space:pre-wrap;word-break:break-word}
.sw{display:inline-flex;align-items:center;gap:7px;font-size:12px;color:var(--dim);cursor:pointer;user-select:none}
.sw input{accent-color:var(--accent);width:15px;height:15px}
.toast{position:fixed;left:50%;bottom:22px;transform:translateX(-50%);padding:8px 15px;border-radius:999px;font-size:12px;font-weight:600;opacity:0;pointer-events:none;transition:opacity .18s;z-index:99}
.toast.show{opacity:1}
footer{text-align:right;font-size:11px;color:var(--faint)}
@media(max-width:900px){.grid{grid-template-columns:1fr}.specs{grid-template-columns:repeat(3,minmax(0,1fr))}}
@media(max-width:600px){body{padding:10px}.fgrid,.rec-grid,.specs{grid-template-columns:1fr}.card{padding:13px}}
</style>
</head>
<body>
<div class="wrap">
  <header class="top glass">
    <div class="row" style="flex:1 1 260px">
      <div class="brand-mark">CP</div>
      <h1>ComfyParty 算力贡献端</h1>
      <span class="chip" id="stChip" style="max-width:260px"><i class="dot"></i><span id="stText">加载中…</span></span>
    </div>
    <div class="row">
      <button class="btn good" id="toggleOnlineBtn">🚀 一键上线</button>
      <button class="btn sm" id="togglePauseBtn" style="display:none">⏸ 暂停</button>
      <button class="btn sm" id="rescanBtn">🔍 重扫</button>
      <button class="btn sm" id="themeBtn" title="切换日/夜主题">◐</button>
    </div>
  </header>

  <div class="grid">
    <div class="col">
      <section class="card glass" id="connCard">
        <div class="head">
          <h2>节点接入设置</h2>
          <div class="row">
            <input type="file" id="importCfgFile" accept=".json,application/json" style="display:none">
            <button class="btn sm" type="button" id="importCfgBtn" title="导入从小锅饭下载的 comfyparty-node.json（也支持直接拖进来）">📂 导入配置</button>
            <button class="btn primary sm" id="saveBtn">💾 保存并应用</button>
          </div>
        </div>
        <div class="fgrid">
          <div class="field full">
            <label>公网中转站（本机无需公网 IP，自动出站连接）</label>
            <select id="fHubPreset"></select>
          </div>
          <div class="field full" id="customHubWrap">
            <label>自定义中转站地址</label>
            <input id="fHub" type="text" placeholder="https://your-site.example/draw">
          </div>
          <div class="field">
            <label>节点接入密钥 (cpw_...)</label>
            <div class="input-group">
              <input id="fKey" type="password" placeholder="网页「贡献算力」里生成">
              <button class="btn sm" type="button" id="eyeKeyBtn" title="显示/隐藏密钥">👁</button>
            </div>
          </div>
          <div class="field">
            <label>节点展示昵称</label>
            <input id="fName" type="text" placeholder="例如：阿泽的4070Ti">
          </div>
        </div>
        <div class="row" style="margin-top:12px;gap:16px">
          <label class="sw"><input type="checkbox" id="fShareOllama"> 共享本机 Ollama 扩写</label>
          <label class="sw"><input type="checkbox" id="fOwnerGuard"> 主人优先自动避让</label>
        </div>
      </section>

      <section class="card glass">
        <div class="head">
          <h2>私人 LoRA 隐私屏蔽</h2>
          <span class="chip good" id="exclChip"><span>已屏蔽 0 个</span></span>
        </div>
        <div class="input-group">
          <input id="addKwInput" type="text" placeholder="输入关键词批量屏蔽（如 private_face），回车添加">
          <button class="btn sm primary" type="button" id="addKwBtn">+ 屏蔽词</button>
        </div>
        <div class="kw-tags" id="kwTags"></div>

        <div class="row" style="justify-content:space-between;margin-top:12px">
          <div class="seg" id="loraTabSeg">
            <button type="button" class="active" data-tab="shared">🟢 公开共享 (<span id="cntShared">0</span>)</button>
            <button type="button" data-tab="excluded">🔒 已屏蔽 (<span id="cntExcl">0</span>)</button>
          </div>
          <input id="loraSearch" type="text" placeholder="搜 LoRA 名称…" style="flex:1;min-width:120px;max-width:210px;padding:5px 9px;font-size:12px">
        </div>
        <div class="lora-box" id="loraListBox"></div>
      </section>

      <details class="card glass fold">
        <summary><span>⚙ 高级硬件与本机服务地址</span></summary>
        <div class="fbody">
          <div class="fgrid">
            <div class="field"><label>本机 ComfyUI 地址</label><input id="fComfy" type="text"></div>
            <div class="field"><label>本机 Ollama 地址</label><input id="fOllama" type="text"></div>
            <div class="field"><label>LoRA 上限（0=自动：8G=4 / 12G=12 / 16G+=16）</label><input id="fMaxLora" type="number" min="0" max="16"></div>
            <div class="field"><label>打游戏避让 GPU 阈值 (%)</label><input id="fGpuUtil" type="number" min="20" max="100"></div>
          </div>
          <div class="row" style="margin-top:10px">
            <label class="sw"><input type="checkbox" id="fNsfw"> 允许本节点接成人向提示词</label>
          </div>
        </div>
      </details>
    </div>

    <div class="col">
      <section class="card glass">
        <div class="head">
          <h2>本机显卡与开放模型</h2>
          <span class="chip accent mono" id="jobsChip"><span>累计出图 0 张</span></span>
        </div>
        <div class="specs">
          <div class="spec"><div class="k">显卡 / LoRA上限</div><div class="v" id="spGpu" title="">--</div></div>
          <div class="spec"><div class="k">有效可用显存</div><div class="v mono" id="spVram">--</div></div>
          <div class="spec"><div class="k">GPU占用 / Ollama</div><div class="v mono" id="spUtil">--</div></div>
        </div>
        <div class="rec-grid" id="recGrid"></div>
      </section>

      <section class="card glass">
        <div class="head">
          <h2>实时运行日志</h2>
          <div class="row">
            <span class="mono" style="font-size:11px;color:var(--faint);max-width:180px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap" id="cfgPathLbl"></span>
            <button class="btn xs" type="button" id="copyLogBtn">复制日志</button>
          </div>
        </div>
        <div class="logs" id="logBox"></div>
      </section>
    </div>
  </div>
  <footer>仅监听 127.0.0.1 本机访问 · Made with 🦴 by 聪明绝顶二狗子</footer>
</div>
<div class="toast glass" id="toast"></div>
<script>
const $ = (id) => document.getElementById(id);
let loadedOnce = false;
let lastState = null;
let excludeList = [];
let loraTab = 'shared';
let dirty = false;

function toast(m){const e=$('toast');e.textContent=m;e.classList.add('show');clearTimeout(e._t);e._t=setTimeout(()=>e.classList.remove('show'),2500);}
function shortName(s){return String(s||'').replace(/^.*[\\/]/,'').replace(/\.safetensors$/i,'');}
function esc(s){return String(s||'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));}

async function api(p, body){
  const r = await fetch(p, body !== undefined ? {method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)} : {});
  const d = await r.json();
  if(!r.ok) throw new Error(d.error || '操作失败');
  return d;
}

function markDirty(flag){
  dirty = flag;
  const b = $('saveBtn');
  b.className = flag ? 'btn warn sm' : 'btn primary sm';
  b.textContent = flag ? '💾 有更改 · 点击应用' : '💾 保存并应用';
}

$('themeBtn').onclick = () => {
  const cur = document.documentElement.dataset.theme === 'dark' ? 'light' : 'dark';
  document.documentElement.dataset.theme = cur;
  localStorage.setItem('cpw-theme', cur);
};

$('eyeKeyBtn').onclick = () => {
  const inp = $('fKey');
  inp.type = inp.type === 'password' ? 'text' : 'password';
};

function syncHubPresets(presets, curUrl){
  const sel = $('fHubPreset');
  const norm = (curUrl || '').replace(/\/+$/, '');
  sel.innerHTML = '';
  (presets || []).forEach(p => {
    const o = document.createElement('option');
    o.value = p.url; o.textContent = p.label;
    sel.appendChild(o);
  });
  const cust = document.createElement('option');
  cust.value = '__custom__'; cust.textContent = '✏️ 手动填写其他中转站地址';
  sel.appendChild(cust);
  const matched = (presets || []).some(p => p.url === norm);
  sel.value = matched ? norm : '__custom__';
  $('customHubWrap').style.display = matched ? 'none' : 'flex';
}

$('fHubPreset').onchange = () => {
  const v = $('fHubPreset').value;
  if(v && v !== '__custom__'){ $('fHub').value = v; $('customHubWrap').style.display = 'none'; }
  else { $('customHubWrap').style.display = 'flex'; $('fHub').focus(); }
  markDirty(true);
};

['fHub','fKey','fName','fComfy','fOllama','fMaxLora','fGpuUtil','fShareOllama','fOwnerGuard','fNsfw'].forEach(id => {
  $(id).addEventListener('change', () => markDirty(true));
});

function renderKwTags(){
  const box = $('kwTags');
  box.innerHTML = '';
  excludeList.forEach((kw, idx) => {
    const sp = document.createElement('span');
    sp.className = 'kw-tag';
    sp.innerHTML = `<span>${esc(kw)}</span><button type="button" title="移除屏蔽词">✕</button>`;
    sp.querySelector('button').onclick = async () => {
      excludeList.splice(idx, 1);
      await saveAndRefresh('已移除屏蔽词：' + kw);
    };
    box.appendChild(sp);
  });
}

function renderLoraList(){
  if(!lastState) return;
  const q = $('loraSearch').value.trim().toLowerCase();
  const src = loraTab === 'shared' ? (lastState.shared_loras || []) : (lastState.excluded_loras || []);
  const filtered = q ? src.filter(x => x.toLowerCase().includes(q)) : src;
  const box = $('loraListBox');
  if(!filtered.length){
    box.innerHTML = `<div class="lora-empty">${loraTab === 'shared' ? '没有匹配的公开 LoRA' : '暂无被屏蔽的 LoRA'}</div>`;
    return;
  }
  box.innerHTML = '';
  filtered.slice(0, 120).forEach(name => {
    const row = document.createElement('div');
    row.className = 'lora-item';
    const sn = shortName(name);
    row.innerHTML = `<span class="lname" title="${esc(name)}">${esc(sn)}</span>` +
      (loraTab === 'shared' ? `<button type="button" class="btn xs danger">🙈 屏蔽</button>` : `<span class="mono" style="font-size:11px;color:var(--faint)">已保护</span>`);
    const btn = row.querySelector('button');
    if(btn){
      btn.onclick = async () => {
        if(!excludeList.includes(sn)) excludeList.push(sn);
        await saveAndRefresh('已隐私屏蔽：' + sn);
      };
    }
    box.appendChild(row);
  });
}

document.querySelectorAll('#loraTabSeg button').forEach(b => {
  b.onclick = () => {
    loraTab = b.dataset.tab;
    document.querySelectorAll('#loraTabSeg button').forEach(x => x.classList.toggle('active', x === b));
    renderLoraList();
  };
});
$('loraSearch').oninput = renderLoraList;

async function addKeywords(){
  const raw = $('addKwInput').value.trim();
  if(!raw) return;
  raw.split(/[,，\s]+/).map(s=>s.trim()).filter(Boolean).forEach(k => {
    if(!excludeList.includes(k)) excludeList.push(k);
  });
  $('addKwInput').value = '';
  await saveAndRefresh('已更新隐私屏蔽规则');
}
$('addKwBtn').onclick = addKeywords;
$('addKwInput').onkeydown = (e) => { if(e.key === 'Enter'){ e.preventDefault(); addKeywords(); } };

function fillForm(cfg, presets){
  $('fHub').value = cfg.hub || '';
  syncHubPresets(presets, cfg.hub || '');
  $('fKey').value = cfg.key || '';
  $('fName').value = cfg.name || '';
  $('fComfy').value = cfg.comfy_url || 'http://127.0.0.1:8188';
  $('fOllama').value = cfg.ollama_url || 'http://127.0.0.1:11434';
  excludeList = [...(cfg.exclude_loras || [])];
  renderKwTags();
  $('fMaxLora').value = cfg.max_loras || 0;
  $('fGpuUtil').value = cfg.max_gpu_util || 65;
  $('fShareOllama').checked = !cfg.no_ollama;
  $('fOwnerGuard').checked = cfg.owner_guard !== false;
  $('fNsfw').checked = Boolean(cfg.allow_nsfw);
  markDirty(false);
}

function readForm(){
  const checks = [...document.querySelectorAll('#recGrid input[type="checkbox"]')];
  const readyChecks = checks.filter(c => !c.disabled);
  const picked = readyChecks.filter(c => c.checked).map(c => c.value);
  const allowed_recipes = picked.length === readyChecks.length ? [] : picked;
  return {
    hub: $('fHub').value.trim(),
    key: $('fKey').value.trim(),
    name: $('fName').value.trim(),
    comfy_url: $('fComfy').value.trim(),
    ollama_url: $('fOllama').value.trim(),
    no_ollama: !$('fShareOllama').checked,
    owner_guard: $('fOwnerGuard').checked,
    allow_nsfw: $('fNsfw').checked,
    max_loras: Number($('fMaxLora').value) || 0,
    max_gpu_util: Number($('fGpuUtil').value) || 65,
    exclude_loras: excludeList,
    allowed_recipes,
  };
}

async function saveAndRefresh(msg){
  try {
    const d = await api('/api/config', readForm());
    $('recGrid').dataset.built = '';
    excludeList = [...(d.config.exclude_loras || [])];
    renderKwTags();
    syncHubPresets(d.hub_presets, d.config.hub);
    render(d);
    markDirty(false);
    toast(msg || '配置已保存并生效');
  } catch(e){ toast(e.message); }
}

async function handleImportJsonText(text){
  try {
    const obj = JSON.parse(text);
    if(!obj || typeof obj !== 'object') throw new Error('JSON 格式不正确');
    if(!obj.hub && !obj.key && !obj.comfy_url) throw new Error('未识别到 ComfyParty 节点配置字段');
    const cur = readForm();
    const merged = {
      ...cur,
      ...obj,
      // Keep local privacy exclude_loras intact if imported file doesn't specify any!
      exclude_loras: (Array.isArray(obj.exclude_loras) && obj.exclude_loras.length)
        ? [...new Set([...(cur.exclude_loras || []), ...obj.exclude_loras])]
        : (cur.exclude_loras || []),
    };
    const d = await api('/api/config', merged);
    $('recGrid').dataset.built = '';
    loadedOnce = false;
    render(d);
    markDirty(false);
    toast('已导入配置文件（中转站：' + (d.config.hub || '') + '），点击右上角即可一键上线！');
  } catch(e){ toast('导入失败：' + e.message); }
}

$('importCfgBtn').onclick = () => $('importCfgFile').click();
$('importCfgFile').onchange = async (e) => {
  const f = e.target.files && e.target.files[0];
  if(!f) return;
  await handleImportJsonText(await f.text());
  e.target.value = '';
};
const connCard = $('connCard');
connCard.ondragover = (e) => { e.preventDefault(); connCard.classList.add('drop-over'); };
connCard.ondragleave = () => connCard.classList.remove('drop-over');
connCard.ondrop = async (e) => {
  e.preventDefault();
  connCard.classList.remove('drop-over');
  const f = e.dataTransfer && e.dataTransfer.files && e.dataTransfer.files[0];
  if(f) await handleImportJsonText(await f.text());
};

function render(d){
  lastState = d;
  if(!loadedOnce){ fillForm(d.config, d.hub_presets); loadedOnce = true; }
  const stMap = {
    idle: ['good','已上线 · 空闲接单'],
    busy_job: ['accent','已上线 · 正在帮画'],
    busy_owner: ['warn','已上线 · 主人优先'],
    paused: ['warn','已上线 · 已暂停'],
    offline: ['', d.conn_status === 'connecting' ? '正在连接中转站…' : (d.last_error ? '异常：' + d.last_error : '已下线')],
  };
  const [cls, txt] = stMap[d.state] || ['', d.state];
  $('stChip').className = 'chip ' + cls;
  $('stText').textContent = txt;
  $('stChip').title = txt;

  const btn = $('toggleOnlineBtn');
  if(d.online_desired){ btn.className = 'btn danger'; btn.textContent = '⏹ 一键下线'; }
  else { btn.className = 'btn good'; btn.textContent = '🚀 一键上线'; }
  const pBtn = $('togglePauseBtn');
  pBtn.style.display = d.connected ? 'inline-flex' : 'none';
  pBtn.textContent = d.paused ? '▶ 恢复' : '⏸ 暂停';

  const gpuTxt = `${d.gpu_name} · ≤${d.max_loras}`;
  $('spGpu').textContent = gpuTxt; $('spGpu').title = gpuTxt;
  $('spVram').textContent = `${d.vram_free_gb} / ${d.vram_total_gb} GB`;
  $('spUtil').textContent = `${d.gpu_util_pct != null ? d.gpu_util_pct + '%' : '--'} / ${d.ollama_models.length ? 'Ollama就绪' : '无Ollama'}`;
  $('jobsChip').querySelector('span').textContent = `累计出图 ${d.jobs_completed} 张`;
  $('exclChip').querySelector('span').textContent = `已物理屏蔽 ${d.excluded_count} 个`;
  $('cntShared').textContent = d.shared_loras_count || 0;
  $('cntExcl').textContent = d.excluded_count || 0;
  $('cfgPathLbl').textContent = shortName(d.config_path || '');
  $('cfgPathLbl').title = d.config_path || '';

  const allow = d.config.allowed_recipes || [];
  const grid = $('recGrid');
  if(!grid.dataset.built || grid.dataset.cnt !== String((d.recipes||[]).length)){
    grid.innerHTML = '';
    (d.recipes || []).forEach(r => {
      const checked = r.ready && (allow.length === 0 || allow.includes(r.id));
      const div = document.createElement('label');
      div.className = 'rec-item' + (r.ready ? '' : ' miss');
      div.innerHTML = `<span class="rname"><input type="checkbox" value="${r.id}" ${checked?'checked':''} ${r.ready?'':'disabled'}> <strong title="${esc(r.name)}">${esc(r.name)}</strong></span><span class="rcnt mono">${r.ready ? r.model_count + ' 底模' : '缺 ' + r.missing.join('/')}</span>`;
      const cb = div.querySelector('input');
      if(cb && !cb.disabled) cb.onchange = () => markDirty(true);
      grid.appendChild(div);
    });
    grid.dataset.built = '1';
    grid.dataset.cnt = String((d.recipes||[]).length);
  }

  renderLoraList();

  const lb = $('logBox');
  const atBottom = lb.scrollHeight - lb.scrollTop - lb.clientHeight < 30;
  lb.textContent = (d.logs || []).join('\n');
  if(atBottom) lb.scrollTop = lb.scrollHeight;
}

async function poll(){ try { render(await api('/api/state')); } catch {} }

$('saveBtn').onclick = () => saveAndRefresh('配置已保存并生效');
$('toggleOnlineBtn').onclick = async () => {
  try {
    if(lastState && lastState.online_desired){
      render(await api('/api/offline', {}));
      toast('已一键下线');
    } else {
      await api('/api/config', readForm());
      markDirty(false);
      render(await api('/api/online', {}));
      toast('正在一键上线…');
    }
  } catch(e){ toast(e.message); }
};
$('togglePauseBtn').onclick = async () => {
  try { render(await api((lastState && lastState.paused) ? '/api/resume' : '/api/pause', {})); } catch(e){ toast(e.message); }
};
$('rescanBtn').onclick = async () => {
  try { $('recGrid').dataset.built = ''; render(await api('/api/rescan', {})); toast('模型重扫完成'); } catch(e){ toast(e.message); }
};
$('copyLogBtn').onclick = async () => {
  try { await navigator.clipboard.writeText($('logBox').textContent); toast('已复制日志'); } catch {}
};

poll();
setInterval(poll, 2500);
</script>
</body>
</html>
"""


def start_local_ui_server(worker: ComfyPartyWorker, port: int) -> http.server.ThreadingHTTPServer:
    class UIHandler(http.server.BaseHTTPRequestHandler):
        def log_message(self, fmt: str, *args: Any) -> None:
            pass

        def _send_json(self, obj: Any, code: int = 200) -> None:
            raw = json.dumps(obj, ensure_ascii=False).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(raw)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(raw)

        def _read_json(self) -> dict[str, Any]:
            ln = int(self.headers.get("Content-Length", "0"))
            raw = self.rfile.read(ln) if ln > 0 else b"{}"
            return json.loads(raw.decode("utf-8", errors="replace")) if raw else {}

        def do_GET(self) -> None:
            path = urllib.parse.urlparse(self.path).path
            if path in ("/", "/index.html"):
                body = LOCAL_UI_HTML.encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
                return
            if path == "/api/state":
                return self._send_json(worker.get_ui_state())
            self.send_error(404)

        def do_POST(self) -> None:
            path = urllib.parse.urlparse(self.path).path
            try:
                if path == "/api/config":
                    body = self._read_json()
                    was_online = worker.online_desired
                    worker.apply_config(body)
                    worker.save_config()
                    try:
                        worker.refresh_capabilities()
                    except Exception:
                        pass
                    if was_online:
                        worker.stop_online()
                        worker.start_online()
                    return self._send_json(worker.get_ui_state())
                if path == "/api/online":
                    worker.start_online()
                    return self._send_json(worker.get_ui_state())
                if path == "/api/offline":
                    worker.stop_online()
                    return self._send_json(worker.get_ui_state())
                if path == "/api/pause":
                    worker.set_paused(True)
                    return self._send_json(worker.get_ui_state())
                if path == "/api/resume":
                    worker.set_paused(False)
                    return self._send_json(worker.get_ui_state())
                if path == "/api/rescan":
                    worker.refresh_capabilities()
                    return self._send_json(worker.get_ui_state())
                self.send_error(404)
            except Exception as exc:
                self._send_json({"error": str(exc)}, code=400)

    srv = http.server.ThreadingHTTPServer(("127.0.0.1", port), UIHandler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv


def main() -> None:
    if hasattr(sys.stdout, "reconfigure"):
        try:
            sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass
    ap = argparse.ArgumentParser(description="ComfyParty 零依赖共享算力贡献端（内置可视化一键上下线控制台）")
    ap.add_argument("--config", default="", help="JSON 配置文件路径（默认读取同目录 worker.local.json）")
    ap.add_argument("--hub", default="", help="ComfyParty Hub 地址（支持 http/https/ws/wss 和子路径）")
    ap.add_argument("--key", default="", help="在网页「贡献算力」里生成的节点密钥")
    ap.add_argument("--name", default="", help="节点展示昵称（例如：阿泽的4070Ti）")
    ap.add_argument("--owner-name", default="", help="主人昵称（仅无密钥本地开发模式有效）")
    ap.add_argument("--comfy-url", default="", help="本机 ComfyUI 地址（默认 http://127.0.0.1:8188）")
    ap.add_argument("--ollama-url", default="", help="本机 Ollama 地址（默认 http://127.0.0.1:11434）")
    ap.add_argument("--no-ollama", action="store_true", help="仅共享生图，不共享本地 Ollama")
    ap.add_argument("--allow-nsfw", action="store_true", help="允许本节点接成人向提示词（默认关闭）")
    ap.add_argument("--no-owner-guard", action="store_true", help="关闭主人优先显存/队列避让")
    ap.add_argument("--max-gpu-util", type=int, default=0, help="GPU 占用超过该百分比时自动让路（默认 65）")
    ap.add_argument("--min-free-vram", type=float, default=0.0, help="外部占用后剩余可用显存低于该 GB 数时让路（默认 2.5）")
    ap.add_argument("--max-loras", type=int, default=-1, help="单次最多挂载 LoRA 数（0=按显存自动：8G=4, 12G=12, 16G+=16）")
    ap.add_argument("--only-recipes", default="", help="仅开放指定配方，逗号分隔（例如 moss_2d,krea2）")
    ap.add_argument("--exclude-loras", default="", help="隐私过滤：排除包含这些关键词/正则的私人 LoRA（逗号分隔）")
    ap.add_argument("--exclude-unets", default="", help="隐私过滤：排除包含这些关键词/正则的私人底模（逗号分隔）")
    ap.add_argument("--ui-port", type=int, default=18289, help="本机可视化控制台端口（仅监听 127.0.0.1，默认 18289）")
    ap.add_argument("--headless", action="store_true", help="纯命令行无控制台模式（直接上线）")
    ap.add_argument("--no-browser", action="store_true", help="启动时不自动弹出浏览器")
    ap.add_argument("--auto-online", action="store_true", help="启动本地控制台的同时立刻自动上线")
    ap.add_argument("--check-models", action="store_true", help="仅检测本机 ComfyUI 模型就绪情况后退出")
    args = ap.parse_args()

    default_cfg_path = Path(args.config) if args.config else (Path(__file__).resolve().parent / "worker.local.json")
    cfg: dict[str, Any] = {
        "hub": DEFAULT_HUB_URL or "http://127.0.0.1:18288",
        "key": "",
        "name": socket.gethostname(),
        "owner_name": "",
        "comfy_url": "http://127.0.0.1:8188",
        "ollama_url": "http://127.0.0.1:11434",
        "no_ollama": False,
        "allow_nsfw": False,
        "owner_guard": True,
        "max_gpu_util": 65,
        "min_free_vram_gb": 2.5,
        "max_loras": 0,
        "allowed_recipes": [],
        "exclude_loras": [],
        "exclude_unets": [],
    }
    has_saved_cfg = default_cfg_path.is_file()
    if has_saved_cfg:
        try:
            cfg.update(json.loads(default_cfg_path.read_text(encoding="utf-8")))
        except Exception:
            pass

    if args.hub:
        cfg["hub"] = args.hub
    if args.key:
        cfg["key"] = args.key
    if args.name:
        cfg["name"] = args.name
    if args.owner_name:
        cfg["owner_name"] = args.owner_name
    if args.comfy_url:
        cfg["comfy_url"] = args.comfy_url
    if args.ollama_url:
        cfg["ollama_url"] = args.ollama_url
    if args.no_ollama:
        cfg["no_ollama"] = True
    if args.allow_nsfw:
        cfg["allow_nsfw"] = True
    if args.no_owner_guard:
        cfg["owner_guard"] = False
    if args.max_gpu_util > 0:
        cfg["max_gpu_util"] = args.max_gpu_util
    if args.min_free_vram > 0:
        cfg["min_free_vram_gb"] = args.min_free_vram
    if args.max_loras >= 0:
        cfg["max_loras"] = args.max_loras
    if args.only_recipes:
        cfg["allowed_recipes"] = [x.strip() for x in args.only_recipes.split(",") if x.strip()]
    if args.exclude_loras:
        cfg["exclude_loras"] = [x.strip() for x in args.exclude_loras.split(",") if x.strip()]
    if args.exclude_unets:
        cfg["exclude_unets"] = [x.strip() for x in args.exclude_unets.split(",") if x.strip()]

    if args.check_models:
        print_model_check_report(cfg["comfy_url"].rstrip("/"), "" if cfg.get("no_ollama") else cfg["ollama_url"].rstrip("/"))
        return

    worker = ComfyPartyWorker(cfg, config_path=default_cfg_path)
    try:
        worker.refresh_capabilities()
    except Exception as exc:
        worker.log(f"首次扫描提示：{exc}")

    should_auto_online = bool(args.headless or args.auto_online or args.hub or args.config)

    if args.headless:
        worker.start_online()
        try:
            while worker.online_desired:
                time.sleep(1.0)
        except KeyboardInterrupt:
            worker.stop_online()
        return

    ui_srv = start_local_ui_server(worker, args.ui_port)
    ui_url = f"http://127.0.0.1:{args.ui_port}/"
    worker.log(f"本机可视化控制台已启动：{ui_url}（一键上下线 / 勾选模型 / 隐私屏蔽）")
    if should_auto_online:
        worker.start_online()
    elif not args.no_browser:
        threading.Timer(0.6, lambda: webbrowser.open(ui_url)).start()

    try:
        while True:
            time.sleep(1.0)
    except KeyboardInterrupt:
        worker.stop_online()
        ui_srv.shutdown()


if __name__ == "__main__":
    main()
