#!/usr/bin/env python3
"""ComfyParty Worker — Zero-dependency cross-platform GPU & Ollama contributor client.

Requirements: Python 3.9+ standard library ONLY (no pip install needed!).
Features:
  - Outbound ws:// / wss:// connection to ComfyParty Hub (no public IP / port forwarding needed)
  - Auto-discovers existing ComfyUI models, CLIPs, VAEs, LoRAs & local Ollama LLMs
  - Local strict SAFE_NODE_WHITELIST verification (rejects arbitrary/unsafe workflow nodes)
  - Owner-first GPU priority (yields automatically if owner runs local ComfyUI or games on GPU)
  - Streams real-time sampling step progress & uploads finished PNGs back to Hub
  - Optional `--check-models` report for contributors who want to see missing starter models

Quick start:
  python comfy_worker.py --hub http://127.0.0.1:18288 --name "4070Ti-主力卡"
  python comfy_worker.py --hub https://your-domain/draw --key cpw_xxx --name "4070Ti-主力卡"
"""

from __future__ import annotations

import argparse
import base64
import hashlib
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
from pathlib import Path
from typing import Any, Optional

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

MODEL_CHECK_HINTS = [
    ("moss_2d", "MOSS 二次元 2.5D", [r"moss"], "moss_image", [r"qwen3\.5|qwen3_5"], [r"flux2[-_]?vae"], "PornMaster_Moss_SFT_Turbo_V2 + qwen3.5_9b + flux2-vae"),
    ("moss_real", "MOSS 胶片写实", [r"moody[-_]?moss|moss"], "moss_image", [r"qwen3\.5|qwen3_5"], [r"flux2[-_]?vae"], "Moody-Moss-Mix-V6 + qwen3.5_9b + flux2-vae"),
    ("krea2", "Krea2 写实人像", [r"krea"], "krea2", [r"qwen3vl|qwen3[-_]?vl"], [r"qwen_image.*vae"], "krea2_raw / Moody-Krea-Mix + qwen3vl_4b + qwen_image_vae"),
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
            f"User-Agent: ComfyParty-Worker/0.1\r\n\r\n"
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

            if opcode == 0x8:  # CLOSE
                self.closed = True
                return 0x8, payload
            if opcode == 0x9:  # PING
                try:
                    self.send_pong(payload)
                except Exception:
                    pass
                continue
            if opcode == 0xA:  # PONG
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
    # Never route localhost calls through system HTTP proxies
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


def probe_nvidia_smi() -> Optional[dict[str, Any]]:
    try:
        kwargs: dict[str, Any] = {"capture_output": True, "text": True, "timeout": 3}
        if os.name == "nt":
            kwargs["creationflags"] = 0x08000000  # CREATE_NO_WINDOW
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


def probe_comfyui(comfy_url: str) -> dict[str, Any]:
    stats = _http_json(f"{comfy_url}/system_stats", timeout=6)
    comfy_ver = (stats.get("system") or {}).get("comfyui_version", "")
    devs = stats.get("devices") or []
    gpu_name = "GPU"
    vram_total_gb = 0.0
    vram_free_gb = 0.0
    if devs:
        raw_name = str(devs[0].get("name") or "GPU")
        cleaned_gpu = re.sub(r"^cuda:\d+\s*", "", raw_name, flags=re.I)
        cleaned_gpu = cleaned_gpu.split(" : ")[0].strip()
        gpu_name = cleaned_gpu or raw_name
        vram_total_gb = round(float(devs[0].get("vram_total", 0)) / (1024**3), 1)
        vram_free_gb = round(float(devs[0].get("vram_free", 0)) / (1024**3), 1)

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

    return {
        "comfy_version": comfy_ver,
        "gpu_name": gpu_name,
        "vram_total_gb": vram_total_gb,
        "vram_free_gb": vram_free_gb,
        "inventory": inventory,
    }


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
    print(f"GPU: {info['gpu_name']} ({info['vram_total_gb']} GB) | ComfyUI {info['comfy_version']}")
    print(
        f"已扫描: Checkpoints={len(inv['checkpoints'])}, UNETs={len(inv['unets'])}, "
        f"CLIPs={len(inv['clips'])}, VAEs={len(inv['vaes'])}, LoRAs={len(inv['loras'])}\n"
    )
    clip_types = set(inv["clip_types"])
    for rid, name, u_pats, ctype, c_pats, v_pats, hint in MODEL_CHECK_HINTS:
        u_hit = [x for x in inv["unets"] if any(re.search(p, x, re.I) for p in u_pats)]
        c_hit = [x for x in inv["clips"] if any(re.search(p, x, re.I) for p in c_pats)]
        v_hit = [x for x in inv["vaes"] if any(re.search(p, x, re.I) for p in v_pats)]
        ct_ok = (ctype in clip_types) if clip_types else True
        if u_hit and c_hit and v_hit and ct_ok:
            print(f"  [OK]   {name:18s} ({rid}) -> 已就绪！匹配 {len(u_hit)} 个底模（默认: {u_hit[0]}）")
        else:
            missing = []
            if not ct_ok:
                missing.append(f"ComfyUI不支持clip类型 {ctype}")
            if not u_hit:
                missing.append("UNET底模")
            if not c_hit:
                missing.append("CLIP编码器")
            if not v_hit:
                missing.append("VAE")
            print(f"  [MISS] {name:18s} ({rid}) -> 缺: {', '.join(missing)} | 参考: {hint}")

    if inv["checkpoints"]:
        print(f"  [OK]   {'SDXL / Illustrious':18s} (sdxl) -> 已就绪！匹配 {len(inv['checkpoints'])} 个 Checkpoint")
    else:
        print(f"  [MISS] {'SDXL / Illustrious':18s} (sdxl) -> 缺: Checkpoint (models/checkpoints/*.safetensors)")

    oll = probe_ollama(ollama_url)
    print(f"\n本地 Ollama ({ollama_url}): {'已就绪 ' + str([m['name'] for m in oll]) if oll else '未检测到（不影响纯生图共享）'}")


# ==============================================================================
# 4. Worker Agent Core
# ==============================================================================
class ComfyPartyWorker:
    def __init__(self, cfg: dict[str, Any]) -> None:
        self.hub_http = cfg["hub"].rstrip("/")
        if self.hub_http.startswith("ws://"):
            self.hub_ws = self.hub_http
            self.hub_http = "http://" + self.hub_http[5:]
        elif self.hub_http.startswith("wss://"):
            self.hub_ws = self.hub_http
            self.hub_http = "https://" + self.hub_http[6:]
        elif self.hub_http.startswith("https://"):
            self.hub_ws = "wss://" + self.hub_http[8:]
        elif self.hub_http.startswith("http://"):
            self.hub_ws = "ws://" + self.hub_http[7:]
        else:
            self.hub_http = "http://" + self.hub_http
            self.hub_ws = "ws://" + cfg["hub"].rstrip("/")

        if not self.hub_ws.endswith("/ws/worker"):
            self.hub_ws = self.hub_ws + "/ws/worker"

        self.worker_key = str(cfg.get("key") or "")
        self.name = str(cfg.get("name") or socket.gethostname())
        self.owner_name = str(cfg.get("owner_name") or "")
        self.comfy_url = str(cfg.get("comfy_url") or "http://127.0.0.1:8188").rstrip("/")
        self.ollama_url = "" if cfg.get("no_ollama") else str(cfg.get("ollama_url") or "http://127.0.0.1:11434").rstrip("/")
        self.allow_nsfw = bool(cfg.get("allow_nsfw", False))
        self.owner_guard = bool(cfg.get("owner_guard", True))
        self.max_gpu_util = int(cfg.get("max_gpu_util", 65))
        self.min_free_vram_gb = float(cfg.get("min_free_vram_gb", 2.5))
        self.allowed_recipes = [x.strip() for x in (cfg.get("allowed_recipes") or []) if x.strip()]

        self.paused = False
        self.busy_job = False
        self.busy_llm = False
        self.last_our_llm_ts = 0.0
        self.our_prompt_ids: set[str] = set()
        self.inventory: dict[str, Any] = {}
        self.gpu_name = "GPU"
        self.vram_total_gb = 0.0
        self.vram_free_gb = 0.0
        self.comfy_version = ""
        self.ollama_models: list[dict[str, Any]] = []
        self.ws: Optional[MiniWSClient] = None
        self.stop_event = threading.Event()
        self.cancel_job_id: Optional[str] = None

    def refresh_capabilities(self) -> None:
        info = probe_comfyui(self.comfy_url)
        self.comfy_version = info["comfy_version"]
        self.gpu_name = info["gpu_name"]
        self.vram_total_gb = info["vram_total_gb"]
        self.vram_free_gb = info["vram_free_gb"]
        self.inventory = info["inventory"]
        self.ollama_models = probe_ollama(self.ollama_url)

    def check_owner_busy(self) -> tuple[bool, str, Optional[int]]:
        if not self.owner_guard:
            nv = probe_nvidia_smi()
            return False, "", (nv["gpu_util_pct"] if nv else None)

        # 1) Check ComfyUI local queue for owner's own jobs
        try:
            q = _http_json(f"{self.comfy_url}/queue", timeout=4)
            for item in (q.get("queue_running") or []) + (q.get("queue_pending") or []):
                pid = item[1] if isinstance(item, list) and len(item) > 1 else ""
                if pid and pid not in self.our_prompt_ids:
                    return True, "主人正在本机 ComfyUI 生图", None
        except Exception:
            pass

        # 2) Check NVIDIA GPU utilization / free VRAM when Worker itself is idle
        nv = probe_nvidia_smi()
        if nv:
            self.vram_free_gb = nv["vram_free_gb"]
            self.vram_total_gb = nv["vram_total_gb"]
            in_our_work = self.busy_job or self.busy_llm or (time.time() - self.last_our_llm_ts < 70.0)
            if not in_our_work:
                if nv["gpu_util_pct"] >= self.max_gpu_util:
                    return True, f"主人正在使用显卡（GPU 占用 {nv['gpu_util_pct']}%）", nv["gpu_util_pct"]
                if nv["vram_free_gb"] < self.min_free_vram_gb:
                    return True, f"本机剩余显存不足（仅剩 {nv['vram_free_gb']} GB）", nv["gpu_util_pct"]
            return False, "", nv["gpu_util_pct"]
        return False, "", None

    def current_state(self) -> tuple[str, str, Optional[int]]:
        if self.paused:
            return "paused", "主人已手动暂停接单", None
        busy_owner, reason, util = self.check_owner_busy()
        if busy_owner and not self.busy_job:
            return "busy_owner", reason, util
        if self.busy_job:
            return "busy_job", "正在执行共享生图任务", util
        return "idle", "", util

    def audit_workflow_locally(self, workflow: dict[str, Any], job_id: str) -> dict[str, Any]:
        """Independent security verification on Worker side before sending to ComfyUI."""
        if not isinstance(workflow, dict) or not workflow or len(workflow) > 40:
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
        for nid, node in cleaned.items():
            if not isinstance(node, dict):
                raise ValueError(f"非法节点 #{nid}")
            ct = str(node.get("class_type") or "")
            if ct not in SAFE_NODE_WHITELIST:
                raise ValueError(f"本地安全策略拦截非白名单节点：{ct}")
            inputs = node.get("inputs") or {}
            if not isinstance(inputs, dict):
                raise ValueError(f"节点 #{nid} inputs 格式错误")

            for field_name, allowed_set in inv_sets.items():
                if field_name in inputs and isinstance(inputs[field_name], str):
                    val = inputs[field_name]
                    if ".." in val or val.startswith(("/", "\\")) or ":" in val:
                        raise ValueError(f"本地安全策略拦截非法路径：{field_name}={val}")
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
            # 1) Local security audit
            safe_wf = self.audit_workflow_locally(workflow_raw, job_id)

            # 2) Owner-first double check
            busy_owner, reason, _ = self.check_owner_busy()
            if self.paused:
                raise RuntimeError("节点已暂停接单")
            if busy_owner:
                raise RuntimeError(f"主人优先让路：{reason}")

            # 3) Connect local ComfyUI WebSocket for live step progress
            client_id = "cp_" + secrets.token_hex(6)
            comfy_ws_url = self.comfy_url.replace("http://", "ws://").replace("https://", "wss://") + f"/ws?clientId={client_id}"
            try:
                comfy_ws = MiniWSClient(comfy_ws_url, timeout=6)
                comfy_ws.connect()
            except Exception:
                comfy_ws = None

            # 4) Submit to local ComfyUI
            ws.send_json({"type": "job_progress", "job_id": job_id, "stage": "已提交本机 ComfyUI，加载模型…", "percent": 5})
            resp = _http_json(f"{self.comfy_url}/prompt", data={"prompt": safe_wf, "client_id": client_id}, timeout=20)
            pid = str(resp.get("prompt_id") or "")
            if not pid:
                raise RuntimeError(f"ComfyUI 拒绝了工作流：{resp}")
            self.our_prompt_ids.add(pid)

            # 5) Wait & stream real-time step progress
            t0 = time.time()
            last_hist_check = 0.0
            finished_entry = None
            while time.time() - t0 < timeout_sec:
                if self.cancel_job_id == job_id:
                    try:
                        _http_json(f"{self.comfy_url}/interrupt", data={}, timeout=4)
                    except Exception:
                        pass
                    raise RuntimeError("任务已被取消或超时熔断")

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
                                    # Execution finished, fetch history right away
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

            # 6) Fetch generated PNG(s) from ComfyUI and upload to Hub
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
            print(f"[Worker] Job {job_id} done ({len(out_images)} img)", flush=True)
        except Exception as exc:
            print(f"[Worker] Job {job_id} failed: {exc}", flush=True)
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
                # Refresh Ollama & ComfyUI models every ~2 minutes when idle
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

    def run_forever(self) -> None:
        backoff = 3
        print(f"[ComfyParty Worker] 节点名: {self.name} | 目标 Hub: {self.hub_ws}", flush=True)
        print(f"[ComfyParty Worker] ComfyUI: {self.comfy_url} | Ollama: {self.ollama_url or '已关闭'}", flush=True)
        print(f"[ComfyParty Worker] 安全白名单节点数: {len(SAFE_NODE_WHITELIST)} | 主人优先避让: {'开启' if self.owner_guard else '关闭'}", flush=True)

        while not self.stop_event.is_set():
            ws: Optional[MiniWSClient] = None
            stop_hb = threading.Event()
            try:
                self.refresh_capabilities()
                st, reason, util = self.current_state()
                print(
                    f"[Worker] 扫描完成: GPU={self.gpu_name} ({self.vram_free_gb}/{self.vram_total_gb} GB), "
                    f"UNET={len(self.inventory['unets'])}, CKPT={len(self.inventory['checkpoints'])}, "
                    f"Ollama={[m['name'] for m in self.ollama_models]}",
                    flush=True,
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
                        "gpu_util_pct": util,
                        "comfy_version": self.comfy_version,
                        "allow_nsfw": self.allow_nsfw,
                        "owner_guard": self.owner_guard,
                        "state": st,
                        "state_reason": reason,
                        "allowed_recipes": self.allowed_recipes,
                        "inventory": self.inventory,
                        "ollama_models": self.ollama_models,
                    }
                )

                hb_thread = threading.Thread(target=self._heartbeat_loop, args=(ws, stop_hb), daemon=True)
                hb_thread.start()
                backoff = 3

                while not self.stop_event.is_set():
                    try:
                        op, raw = ws.recv(timeout=30.0)
                    except socket.timeout:
                        ws.send_ping()
                        continue
                    if op == 0x8:
                        print("[Worker] Hub 关闭了连接", flush=True)
                        break
                    if op != 0x1:
                        continue
                    msg = json.loads(raw.decode("utf-8", errors="ignore"))
                    mtype = msg.get("type")
                    if mtype == "welcome":
                        print(f"[Worker] 上线成功！{msg.get('message', '')} -> {msg.get('matched_recipes')}", flush=True)
                    elif mtype == "error":
                        print(f"[Worker] Hub 拒绝接入：{msg.get('error')}", flush=True)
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
                            print("[Worker] 收到指令：已暂停接单", flush=True)
                        elif act == "resume":
                            self.paused = False
                            print("[Worker] 收到指令：恢复接单", flush=True)
                        elif act == "toggle_nsfw":
                            self.allow_nsfw = bool(msg.get("value"))
                            print(f"[Worker] 收到指令：allow_nsfw={self.allow_nsfw}", flush=True)
            except KeyboardInterrupt:
                self.stop_event.set()
                break
            except Exception as exc:
                print(f"[Worker] 连接/探测异常：{exc}，{backoff} 秒后重试…", flush=True)
            finally:
                stop_hb.set()
                if ws:
                    ws.close()
                self.ws = None

            if not self.stop_event.is_set():
                time.sleep(backoff)
                backoff = min(30, backoff + 3)


def main() -> None:
    if hasattr(sys.stdout, "reconfigure"):
        try:
            sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass
    ap = argparse.ArgumentParser(description="ComfyParty 零依赖共享算力贡献端")
    ap.add_argument("--config", help="JSON 配置文件路径（可选）")
    ap.add_argument("--hub", default="http://127.0.0.1:18288", help="ComfyParty Hub 地址（支持 http/https/ws/wss 和子路径）")
    ap.add_argument("--key", default="", help="在网页「贡献算力」里生成的节点密钥")
    ap.add_argument("--name", default="", help="节点展示昵称（例如：阿泽的4070Ti）")
    ap.add_argument("--owner-name", default="", help="主人昵称（仅无密钥本地开发模式有效）")
    ap.add_argument("--comfy-url", default="http://127.0.0.1:8188", help="本机 ComfyUI 地址")
    ap.add_argument("--ollama-url", default="http://127.0.0.1:11434", help="本机 Ollama 地址（同机扩写）")
    ap.add_argument("--no-ollama", action="store_true", help="仅共享生图，不共享本地 Ollama")
    ap.add_argument("--allow-nsfw", action="store_true", help="允许本节点接成人向提示词（默认关闭）")
    ap.add_argument("--no-owner-guard", action="store_true", help="关闭主人优先显存/队列避让（仅专用机推荐）")
    ap.add_argument("--max-gpu-util", type=int, default=65, help="GPU 占用超过该百分比时自动让路（默认 65）")
    ap.add_argument("--min-free-vram", type=float, default=2.5, help="剩余显存低于该 GB 数时自动让路（默认 2.5）")
    ap.add_argument("--only-recipes", default="", help="仅开放指定配方，逗号分隔（例如 moss_2d,krea2）")
    ap.add_argument("--check-models", action="store_true", help="仅检测本机 ComfyUI 模型就绪情况后退出")
    args = ap.parse_args()

    cfg: dict[str, Any] = {
        "hub": args.hub,
        "key": args.key,
        "name": args.name or socket.gethostname(),
        "owner_name": args.owner_name,
        "comfy_url": args.comfy_url,
        "ollama_url": args.ollama_url,
        "no_ollama": args.no_ollama,
        "allow_nsfw": args.allow_nsfw,
        "owner_guard": not args.no_owner_guard,
        "max_gpu_util": args.max_gpu_util,
        "min_free_vram_gb": args.min_free_vram,
        "allowed_recipes": [x.strip() for x in args.only_recipes.split(",") if x.strip()],
    }

    if args.config:
        cpath = Path(args.config)
        loaded = json.loads(cpath.read_text(encoding="utf-8"))
        cfg.update(loaded)

    if args.check_models:
        print_model_check_report(cfg["comfy_url"].rstrip("/"), "" if cfg.get("no_ollama") else cfg["ollama_url"].rstrip("/"))
        return

    worker = ComfyPartyWorker(cfg)
    worker.run_forever()


if __name__ == "__main__":
    main()
