"""Built-in audited ComfyUI model recipes, style presets with VRAM-aware LoRA caps,
auto-discovery matching, and safe workflow builder.

Security contract:
  - Web clients NEVER submit raw ComfyUI workflow JSON.
  - Hub builds graphs strictly from audited recipes using SAFE_NODE_WHITELIST.
  - Every model/CLIP/VAE/LoRA filename MUST come from the Worker's own reported inventory.
  - LoRA count is capped by each Worker's VRAM-aware `max_loras` hardware limit.
  - Workers independently re-validate every class_type, path, privacy blocklist, and LoRA cap.
"""

from __future__ import annotations

import re
from typing import Any, Optional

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

DEFAULT_NEGATIVE = (
    "worst quality, low quality, bad anatomy, bad hands, extra fingers, missing fingers, "
    "extra toes, deformed, watermark, text, signature, jpeg artifacts, blurry"
)

MOSS_QUALITY_PREFIX = (
    "<|visual|>luminous<|/visual|>\n"
    "masterpiece, best quality, very aesthetic, ultra-detailed, high contrast,"
)

RECIPE_CATALOG: list[dict[str, Any]] = [
    {
        "id": "moss_2d",
        "name": "MOSS 二次元 2.5D",
        "family": "MOSS-Image",
        "badge": "中文直出",
        "description": "MOSS-Image 5B DiT 二次元半厚涂路线，原生支持纯中文长提示词，12 步高速高质。",
        "default_lang": "zh",
        "prompt_mode": "natural",
        "default_style": "二次元2.5D",
        "default_width": 1024,
        "default_height": 1536,
        "default_steps": 12,
        "min_steps": 4,
        "max_steps": 30,
        "default_cfg": 1.0,
        "default_negative": DEFAULT_NEGATIVE,
        "clip_type": "moss_image",
        "unet_patterns": [r"pornmaster.*moss", r"moss.*sft", r"moss.*turbo", r"moss"],
        "clip_patterns": [r"qwen3\.5", r"qwen3_5", r"moss"],
        "vae_patterns": [r"flux2[-_]?vae"],
        "lora_hint_patterns": [r"moss", r"luminous", r"komore", r"hina", r"feverdream", r"ruby", r"detail"],
        "presets": [
            {
                "id": "moss_2d_full",
                "name": "🌟 满血二次元完全体（推荐）",
                "style": "二次元2.5D",
                "steps": 12,
                "cfg": 1.0,
                "lora_rules": [
                    {"pattern": r"moss_image_sft_4step|moss.*4step", "strength": 1.0},
                    {"pattern": r"moss-masterpieces", "strength": 1.0},
                    {"pattern": r"moss_RBEv2", "strength": 0.51},
                    {"pattern": r"rubyprilora", "strength": 0.60},
                    {"pattern": r"asianMix|hina_MOSS", "strength": 0.55},
                    {"pattern": r"moss_detailer", "strength": 0.50},
                    {"pattern": r"moss_detail_slider|detail_slider", "strength": 0.80},
                    {"pattern": r"komorebeams|9d6_komore", "strength": 0.50},
                    {"pattern": r"luminous_sft", "strength": 0.40},
                    {"pattern": r"context_detaile", "strength": 0.40},
                    {"pattern": r"feverdream", "strength": 0.30},
                ],
            },
            {
                "id": "moss_2d_luminous",
                "name": "✨ 璀璨 2.5D 均衡（4 LoRA）",
                "style": "二次元2.5D",
                "steps": 12,
                "cfg": 1.0,
                "lora_rules": [
                    {"pattern": r"moss_image_sft_4step|moss.*4step", "strength": 1.0},
                    {"pattern": r"luminous_sft", "strength": 0.75},
                    {"pattern": r"moss_detailer", "strength": 0.50},
                    {"pattern": r"komorebeams|9d6_komore", "strength": 0.50},
                ],
            },
            {
                "id": "moss_2d_anime",
                "name": "🌸 清透日系插画",
                "style": "清透日系",
                "steps": 12,
                "cfg": 1.0,
                "lora_rules": [
                    {"pattern": r"moss_image_sft_4step|moss.*4step", "strength": 1.0},
                    {"pattern": r"asianMix|hina_MOSS", "strength": 0.65},
                    {"pattern": r"moss-masterpieces", "strength": 0.60},
                    {"pattern": r"context_detaile", "strength": 0.40},
                ],
            },
            {
                "id": "moss_2d_lite",
                "name": "⚡ 轻量极速（1 LoRA 省显存）",
                "style": "二次元2.5D",
                "steps": 10,
                "cfg": 1.0,
                "lora_rules": [
                    {"pattern": r"moss_image_sft_4step|moss.*4step", "strength": 1.0},
                ],
            },
        ],
        "starter_hint": {
            "unet": "PornMaster_Moss_SFT_Turbo_V2_int8_convrot.safetensors",
            "clip": "qwen3.5_9b_int8_convrot.safetensors (CLIP type: moss_image)",
            "vae": "flux2-vae.safetensors",
            "lora": "moss_image_sft_4step_v2.0.safetensors (可选加速)",
        },
    },
    {
        "id": "moss_real",
        "name": "MOSS 胶片写实",
        "family": "MOSS-Image",
        "badge": "中文直出",
        "description": "MOSS-Image 通透自然光胶片人像，原生中文理解优秀，纯原生节点无插件依赖。",
        "default_lang": "zh",
        "prompt_mode": "natural",
        "default_style": "写实胶片",
        "default_width": 1024,
        "default_height": 1408,
        "default_steps": 20,
        "min_steps": 8,
        "max_steps": 35,
        "default_cfg": 2.5,
        "default_negative": DEFAULT_NEGATIVE,
        "clip_type": "moss_image",
        "unet_patterns": [r"moody[-_]?moss", r"moss(?!.*pornmaster)", r"moss"],
        "clip_patterns": [r"qwen3\.5", r"qwen3_5", r"moss"],
        "vae_patterns": [r"flux2[-_]?vae"],
        "lora_hint_patterns": [r"moss_detailer", r"context_detaile", r"moss"],
        "presets": [
            {
                "id": "moss_real_clean",
                "name": "纯净自然胶片（推荐）",
                "style": "写实胶片",
                "steps": 20,
                "cfg": 2.5,
                "lora_rules": [],
            },
            {
                "id": "moss_real_detail",
                "name": "质感细节强化",
                "style": "写实胶片",
                "steps": 20,
                "cfg": 2.5,
                "lora_rules": [
                    {"pattern": r"moss_detailer", "strength": 0.40},
                    {"pattern": r"context_detaile", "strength": 0.35},
                ],
            },
        ],
        "starter_hint": {
            "unet": "Moody-Moss-Mix-V6 或官方 MOSS-Image UNET",
            "clip": "qwen3.5_9b_w4a8_gptq.safetensors / qwen3.5_9b_int8_convrot.safetensors",
            "vae": "flux2-vae.safetensors",
        },
    },
    {
        "id": "krea2",
        "name": "Krea2 写实人像",
        "family": "Krea2",
        "badge": "极速写实",
        "description": "Krea 2 / Moody-Krea 写实质感主力，8 步极速出图，皮肤与自然光影表现极佳。",
        "default_lang": "en",
        "prompt_mode": "natural",
        "default_style": "写实胶片",
        "default_width": 1024,
        "default_height": 1344,
        "default_steps": 8,
        "min_steps": 4,
        "max_steps": 28,
        "default_cfg": 1.0,
        "default_negative": "",
        "clip_type": "krea2",
        "unet_patterns": [r"moody[-_]?krea.*v8", r"krea2", r"krea"],
        "clip_patterns": [r"qwen3vl", r"qwen3[-_]?vl"],
        "vae_patterns": [r"qwen_image_vae", r"qwen_image_2\.1_vae"],
        "lora_hint_patterns": [r"krea2_turbo", r"k2-v", r"krea"],
        "presets": [
            {
                "id": "krea2_natural",
                "name": "自然光 8 步直出（推荐）",
                "style": "写实胶片",
                "steps": 8,
                "cfg": 1.0,
                "lora_rules": [],
            },
            {
                "id": "krea2_turbo4",
                "name": "Turbo 4 步极速",
                "style": "写实胶片",
                "steps": 4,
                "cfg": 1.0,
                "lora_rules": [
                    {"pattern": r"krea2_turbo_4step|krea2_turbo", "strength": 0.65},
                ],
            },
        ],
        "starter_hint": {
            "unet": "krea2_raw_int8_convrot.safetensors 或 Moody-Krea-Mix-v8",
            "clip": "qwen3vl_4b_fp8_scaled.safetensors (CLIP type: krea2)",
            "vae": "qwen_image_vae.safetensors",
        },
    },
    {
        "id": "z_image",
        "name": "Z-Image 极速出图",
        "family": "Z-Image",
        "badge": "超快省显存",
        "description": "Z-Image Turbo / Moody Real 系列，9 步极速出图且极省显存，8G~12G 显卡轻松跑。",
        "default_lang": "en",
        "prompt_mode": "natural",
        "default_style": "写实胶片",
        "default_width": 896,
        "default_height": 1280,
        "default_steps": 9,
        "min_steps": 4,
        "max_steps": 24,
        "default_cfg": 1.0,
        "default_negative": "",
        "clip_type": "lumina2",
        "unet_patterns": [
            r"z[-_]?image",
            r"moody[-_]?real",
            r"moody[-_]?desire",
            r"moody[-_]?amateur",
            r"moody[-_]?vivid",
            r"moody[-_]?pro",
            r"moody[-_]?wild",
        ],
        "clip_patterns": [r"qwen_3_4b", r"qwen3[-_]?4b", r"qwen_3_8b", r"qwen_3_06b"],
        "vae_patterns": [r"^ae\.safetensors$", r"(^|[/\\])ae\.safetensors$"],
        "lora_hint_patterns": [r"小圆脸", r"zib", r"moody", r"z[-_]?image"],
        "presets": [
            {
                "id": "z_image_fast",
                "name": "极速自然光（最省显存）",
                "style": "写实胶片",
                "steps": 9,
                "cfg": 1.0,
                "lora_rules": [],
            },
            {
                "id": "z_image_cute",
                "name": "柔和萌系人像",
                "style": "清透日系",
                "steps": 9,
                "cfg": 1.0,
                "lora_rules": [
                    {"pattern": r"小圆脸|moody-distillation", "strength": 0.65},
                ],
            },
        ],
        "starter_hint": {
            "unet": "z_image_turbo_bf16.safetensors 或 Moody-Real / Amateur 系列",
            "clip": "qwen_3_4b_fp8_mixed.safetensors (CLIP type: lumina2)",
            "vae": "ae.safetensors",
        },
    },
    {
        "id": "qwen_image",
        "name": "Qwen-Image 2512",
        "family": "Qwen-Image",
        "badge": "中文文字强",
        "description": "通义千问原生生图架构，中文语义和画面内文字排版理解强。",
        "default_lang": "zh",
        "prompt_mode": "natural",
        "default_style": "电影质感",
        "default_width": 1024,
        "default_height": 1344,
        "default_steps": 20,
        "min_steps": 8,
        "max_steps": 36,
        "default_cfg": 3.5,
        "default_negative": DEFAULT_NEGATIVE,
        "clip_type": "qwen_image",
        "unet_patterns": [r"qwen[-_]?image"],
        "clip_patterns": [r"qwen_2\.5_vl", r"qwen2\.5.*vl"],
        "vae_patterns": [r"qwen_image_vae", r"qwen_image_2\.1_vae"],
        "lora_hint_patterns": [r"qwen_image.*turbo", r"qwen_MCNL", r"qwen"],
        "presets": [
            {
                "id": "qwen_std",
                "name": "标准高清 20 步",
                "style": "电影质感",
                "steps": 20,
                "cfg": 3.5,
                "lora_rules": [],
            },
            {
                "id": "qwen_turbo",
                "name": "Turbo 加速 8 步",
                "style": "电影质感",
                "steps": 8,
                "cfg": 1.5,
                "lora_rules": [
                    {"pattern": r"qwen_image.*turbo", "strength": 0.80},
                ],
            },
        ],
        "starter_hint": {
            "unet": "qwen_image_2512_fp8_e4m3fn.safetensors",
            "clip": "qwen_2.5_vl_7b_fp8_scaled.safetensors (CLIP type: qwen_image)",
            "vae": "qwen_image_vae.safetensors",
        },
    },
    {
        "id": "flux2_klein",
        "name": "Flux.2 Klein 9B",
        "family": "Flux.2",
        "badge": "轻量新架构",
        "description": "Flux.2 Klein 9B 轻量高速模型，构图精准、细节锐利。",
        "default_lang": "en",
        "prompt_mode": "natural",
        "default_style": "电影质感",
        "default_width": 1024,
        "default_height": 1344,
        "default_steps": 8,
        "min_steps": 4,
        "max_steps": 28,
        "default_cfg": 1.0,
        "default_negative": "",
        "clip_type": "flux2",
        "unet_patterns": [r"flux[-_.]?2[-_]?klein", r"klein[-_]?9b", r"klein[-_]?4b"],
        "clip_patterns": [r"qwen_3_8b", r"qwen_3_4b", r"qwen3"],
        "vae_patterns": [r"flux2[-_]?vae"],
        "lora_hint_patterns": [r"klein", r"flux2"],
        "presets": [
            {
                "id": "flux2_std",
                "name": "Flux.2 标准 8 步",
                "style": "电影质感",
                "steps": 8,
                "cfg": 1.0,
                "lora_rules": [],
            },
        ],
        "starter_hint": {
            "unet": "flux-2-klein-9b-kv-fp8.safetensors",
            "clip": "qwen_3_8b_fp8mixed.safetensors (CLIP type: flux2)",
            "vae": "flux2-vae.safetensors",
        },
    },
    {
        "id": "sdxl",
        "name": "SDXL / Illustrious",
        "family": "SDXL",
        "badge": "全网通用",
        "description": "经典一体化 Checkpoint 路线（SDXL / Illustrious / Pony / NoobAI），老玩家即插即用。",
        "default_lang": "en",
        "prompt_mode": "tags",
        "default_style": "二次元2.5D",
        "default_width": 896,
        "default_height": 1280,
        "default_steps": 24,
        "min_steps": 12,
        "max_steps": 40,
        "default_cfg": 5.5,
        "default_negative": "worst quality, low quality, bad anatomy, bad hands, extra digits, watermark, signature, blurry",
        "uses_checkpoint": True,
        "lora_hint_patterns": [r"DynamicPose", r"People'sWorks", r"illustrious", r"ilus", r"pony", r"sdxl", r"noob"],
        "presets": [
            {
                "id": "sdxl_clean",
                "name": "经典纯净直出（推荐）",
                "style": "二次元2.5D",
                "steps": 24,
                "cfg": 5.5,
                "lora_rules": [],
            },
            {
                "id": "sdxl_enhanced",
                "name": "动态构图与光影增强",
                "style": "二次元2.5D",
                "steps": 24,
                "cfg": 5.5,
                "lora_rules": [
                    {"pattern": r"DynamicPose", "strength": 0.60},
                    {"pattern": r"People'sWorks|MoriiMee", "strength": 0.55},
                ],
            },
        ],
        "starter_hint": {
            "checkpoint": "任意 SDXL / Illustrious / Pony .safetensors 底模（放在 models/checkpoints/）",
        },
    },
]

RECIPE_MAP: dict[str, dict[str, Any]] = {r["id"]: r for r in RECIPE_CATALOG}


def recommended_max_loras(vram_total_gb: float) -> int:
    if vram_total_gb <= 0:
        return 8
    if vram_total_gb < 10.0:
        return 4
    if vram_total_gb < 16.0:
        return 12
    return 16


def _match_ranked(candidates: list[str], patterns: list[str]) -> list[str]:
    out: list[str] = []
    seen: set[str] = set()
    for pat in patterns:
        rx = re.compile(pat, re.I)
        for name in candidates:
            if name not in seen and rx.search(name):
                out.append(name)
                seen.add(name)
    return out


def _resolve_presets(
    rec: dict[str, Any],
    avail_loras: list[str],
    max_loras: int,
) -> list[dict[str, Any]]:
    resolved: list[dict[str, Any]] = []
    cap = max(0, int(max_loras))
    for p in rec.get("presets") or []:
        bound: list[dict[str, Any]] = []
        used: set[str] = set()
        for rule in p.get("lora_rules") or []:
            if len(bound) >= cap:
                break
            rx = re.compile(rule["pattern"], re.I)
            hit = next((x for x in avail_loras if x not in used and rx.search(x)), None)
            if hit:
                used.add(hit)
                bound.append({"name": hit, "strength": float(rule.get("strength", 0.7))})
        resolved.append(
            {
                "id": p["id"],
                "name": p["name"],
                "style": p.get("style", rec.get("default_style", "")),
                "steps": int(p.get("steps", rec["default_steps"])),
                "cfg": float(p.get("cfg", rec["default_cfg"])),
                "loras": bound,
            }
        )
    return resolved


def match_inventory(
    inventory: dict[str, Any],
    allowed_recipes: Optional[list[str]] = None,
    max_loras: int = 4,
) -> list[dict[str, Any]]:
    """Inspect a Worker's ComfyUI inventory and return ready recipes + resolved VRAM-safe presets."""
    checkpoints: list[str] = list(inventory.get("checkpoints") or [])
    unets: list[str] = list(inventory.get("unets") or [])
    clips: list[str] = list(inventory.get("clips") or [])
    clip_types: set[str] = set(inventory.get("clip_types") or [])
    vaes: list[str] = list(inventory.get("vaes") or [])
    loras: list[str] = list(inventory.get("loras") or [])
    nodes: set[str] = set(inventory.get("nodes") or [])

    allow_set = {x.strip() for x in (allowed_recipes or []) if x.strip()}
    matched: list[dict[str, Any]] = []

    for rec in RECIPE_CATALOG:
        rid = rec["id"]
        if allow_set and rid not in allow_set:
            continue

        if rec.get("uses_checkpoint"):
            if not checkpoints or "CheckpointLoaderSimple" not in nodes:
                continue
            rec_loras = _match_ranked(loras, rec.get("lora_hint_patterns") or []) or loras[:24]
            presets = _resolve_presets(rec, loras, max_loras)
            matched.append(
                {
                    "recipe_id": rid,
                    "name": rec["name"],
                    "family": rec["family"],
                    "badge": rec["badge"],
                    "models": checkpoints[:30],
                    "default_model": checkpoints[0],
                    "clip": None,
                    "vae": None,
                    "loras": rec_loras[:30],
                    "presets": presets,
                    "max_loras": max_loras,
                    "has_spectrum": False,
                }
            )
            continue

        if "UNETLoader" not in nodes or "CLIPLoader" not in nodes or "VAELoader" not in nodes:
            continue
        req_clip_type = rec.get("clip_type")
        if req_clip_type and clip_types and req_clip_type not in clip_types:
            continue

        m_unets = _match_ranked(unets, rec.get("unet_patterns") or [])
        m_clips = _match_ranked(clips, rec.get("clip_patterns") or [])
        m_vaes = _match_ranked(vaes, rec.get("vae_patterns") or [])
        if not (m_unets and m_clips and m_vaes):
            continue

        hint_loras = _match_ranked(loras, rec.get("lora_hint_patterns") or [])
        presets = _resolve_presets(rec, loras, max_loras)
        matched.append(
            {
                "recipe_id": rid,
                "name": rec["name"],
                "family": rec["family"],
                "badge": rec["badge"],
                "models": m_unets[:30],
                "default_model": m_unets[0],
                "clip": m_clips[0],
                "vae": m_vaes[0],
                "loras": hint_loras[:30],
                "presets": presets,
                "max_loras": max_loras,
                "has_spectrum": "MossSpectrumKSampler" in nodes,
            }
        )

    return matched


def _clamp_dim(val: Any, default: int) -> int:
    try:
        n = int(val)
    except Exception:
        n = default
    n = max(512, min(1536, n))
    return (n // 32) * 32


def build_safe_workflow(
    recipe_id: str,
    worker_match: dict[str, Any],
    worker_inventory: dict[str, Any],
    params: dict[str, Any],
    job_id: str,
    max_loras: int = 4,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Build a strictly whitelisted ComfyUI API workflow graph from pure parameters."""
    rec = RECIPE_MAP.get(recipe_id)
    if not rec:
        raise ValueError(f"未知的模型配方: {recipe_id}")

    avail_nodes: set[str] = set(worker_inventory.get("nodes") or [])
    avail_loras: set[str] = set(worker_inventory.get("loras") or [])
    lora_cap = max(0, min(16, int(max_loras or worker_match.get("max_loras") or 12)))

    prompt_text = str(params.get("prompt") or "").strip()
    if not prompt_text:
        raise ValueError("提示词不能为空")
    if len(prompt_text) > 4000:
        prompt_text = prompt_text[:4000]

    # Resolve preset defaults if preset_id provided
    preset_id = str(params.get("preset_id") or "").strip()
    matched_presets: list[dict[str, Any]] = worker_match.get("presets") or []
    chosen_preset = next((p for p in matched_presets if p["id"] == preset_id), None)
    if not chosen_preset and matched_presets and params.get("loras") is None:
        chosen_preset = matched_presets[0]

    negative_text = str(
        params.get("negative") if params.get("negative") is not None else rec.get("default_negative", "")
    ).strip()[:2000]
    width = _clamp_dim(params.get("width"), rec["default_width"])
    height = _clamp_dim(params.get("height"), rec["default_height"])
    default_steps = chosen_preset["steps"] if chosen_preset else rec["default_steps"]
    default_cfg = chosen_preset["cfg"] if chosen_preset else rec["default_cfg"]
    steps = max(rec["min_steps"], min(rec["max_steps"], int(params.get("steps") or default_steps)))
    seed = int(params.get("seed") or 0)
    if seed <= 0:
        import random

        seed = random.randint(1, 2_000_000_000)

    cfg = float(params.get("cfg") if params.get("cfg") is not None else default_cfg)
    cfg = max(1.0, min(12.0, round(cfg, 2)))

    allowed_models: list[str] = worker_match.get("models") or []
    chosen_model = str(params.get("model_name") or "").strip()
    if not chosen_model or chosen_model not in allowed_models:
        chosen_model = worker_match["default_model"]

    # Validate LoRAs against Worker's real LoRA list AND hardware `lora_cap`
    raw_loras = params.get("loras")
    if raw_loras is None and chosen_preset:
        raw_loras = chosen_preset.get("loras") or []
    selected_loras: list[tuple[str, float]] = []
    seen_loras: set[str] = set()
    if isinstance(raw_loras, list):
        for item in raw_loras:
            if len(selected_loras) >= lora_cap:
                break
            if not isinstance(item, dict):
                continue
            lname = str(item.get("name") or "").strip()
            if lname and lname in avail_loras and lname not in seen_loras:
                seen_loras.add(lname)
                st = max(-1.5, min(2.0, float(item.get("strength", 0.75))))
                selected_loras.append((lname, round(st, 2)))

    prefix = f"ComfyParty/{job_id}"
    graph: dict[str, Any] = {}
    nid = 10

    def next_id() -> str:
        nonlocal nid
        nid += 1
        return str(nid)

    if rec.get("uses_checkpoint"):
        ck_id = next_id()
        graph[ck_id] = {"class_type": "CheckpointLoaderSimple", "inputs": {"ckpt_name": chosen_model}}
        model_ref = [ck_id, 0]
        clip_ref = [ck_id, 1]
        vae_ref = [ck_id, 2]

        for lname, st in selected_loras:
            lid = next_id()
            graph[lid] = {
                "class_type": "LoraLoader",
                "inputs": {
                    "model": model_ref,
                    "clip": clip_ref,
                    "lora_name": lname,
                    "strength_model": st,
                    "strength_clip": st,
                },
            }
            model_ref = [lid, 0]
            clip_ref = [lid, 1]

        pos_id = next_id()
        graph[pos_id] = {"class_type": "CLIPTextEncode", "inputs": {"clip": clip_ref, "text": prompt_text}}
        neg_id = next_id()
        graph[neg_id] = {"class_type": "CLIPTextEncode", "inputs": {"clip": clip_ref, "text": negative_text}}
        lat_id = next_id()
        graph[lat_id] = {
            "class_type": "EmptyLatentImage",
            "inputs": {"width": width, "height": height, "batch_size": 1},
        }
        samp_id = next_id()
        graph[samp_id] = {
            "class_type": "KSampler",
            "inputs": {
                "model": model_ref,
                "positive": [pos_id, 0],
                "negative": [neg_id, 0],
                "latent_image": [lat_id, 0],
                "seed": seed,
                "steps": steps,
                "cfg": cfg,
                "sampler_name": "euler_ancestral",
                "scheduler": "karras",
                "denoise": 1.0,
            },
        }
        dec_id = next_id()
        graph[dec_id] = {"class_type": "VAEDecode", "inputs": {"samples": [samp_id, 0], "vae": vae_ref}}
        save_src = [dec_id, 0]

    else:
        unet_id = next_id()
        graph[unet_id] = {
            "class_type": "UNETLoader",
            "inputs": {"unet_name": chosen_model, "weight_dtype": "default"},
        }
        clip_id = next_id()
        graph[clip_id] = {
            "class_type": "CLIPLoader",
            "inputs": {
                "clip_name": worker_match["clip"],
                "type": rec["clip_type"],
                "device": "default",
            },
        }
        vae_id = next_id()
        graph[vae_id] = {"class_type": "VAELoader", "inputs": {"vae_name": worker_match["vae"]}}

        model_ref = [unet_id, 0]
        clip_ref = [clip_id, 0]
        vae_ref = [vae_id, 0]

        for lname, st in selected_loras:
            lid = next_id()
            graph[lid] = {
                "class_type": "LoraLoaderModelOnly",
                "inputs": {"model": model_ref, "lora_name": lname, "strength_model": st},
            }
            model_ref = [lid, 0]

        final_prompt = prompt_text
        if recipe_id == "moss_2d" and "<|visual|>" not in final_prompt:
            final_prompt = f"{MOSS_QUALITY_PREFIX} {final_prompt}"

        pos_id = next_id()
        graph[pos_id] = {"class_type": "CLIPTextEncode", "inputs": {"clip": clip_ref, "text": final_prompt}}

        if recipe_id in ("krea2", "z_image", "flux2_klein") and not negative_text:
            neg_id = next_id()
            graph[neg_id] = {"class_type": "ConditioningZeroOut", "inputs": {"conditioning": [pos_id, 0]}}
        else:
            neg_id = next_id()
            graph[neg_id] = {"class_type": "CLIPTextEncode", "inputs": {"clip": clip_ref, "text": negative_text}}

        lat_id = next_id()
        if recipe_id in ("moss_2d", "moss_real", "flux2_klein") and "EmptyFlux2LatentImage" in avail_nodes:
            graph[lat_id] = {
                "class_type": "EmptyFlux2LatentImage",
                "inputs": {"width": width, "height": height, "batch_size": 1},
            }
        elif recipe_id == "qwen_image" and "EmptySD3LatentImage" in avail_nodes:
            graph[lat_id] = {
                "class_type": "EmptySD3LatentImage",
                "inputs": {"width": width, "height": height, "batch_size": 1},
            }
        else:
            graph[lat_id] = {
                "class_type": "EmptyLatentImage",
                "inputs": {"width": width, "height": height, "batch_size": 1},
            }

        if recipe_id == "moss_2d" and "MossSpectrumKSampler" in avail_nodes:
            samp_id = next_id()
            graph[samp_id] = {
                "class_type": "MossSpectrumKSampler",
                "inputs": {
                    "model": model_ref,
                    "positive": [pos_id, 0],
                    "negative": [neg_id, 0],
                    "latent_image": [lat_id, 0],
                    "seed": seed,
                    "steps": steps,
                    "cfg": cfg,
                    "sampler_name": "er_sde",
                    "scheduler": "simple",
                    "denoise": 1.0,
                    "shift": 5.0,
                    "uncond_skip_layers": "22",
                    "spectrum": True,
                    "flex_window": 0.5,
                    "compile": False,
                },
            }
        else:
            if recipe_id in ("moss_2d", "moss_real"):
                ms_id = next_id()
                graph[ms_id] = {"class_type": "ModelSamplingAuraFlow", "inputs": {"model": model_ref, "shift": 5.0}}
                model_ref = [ms_id, 0]
                sampler_name, scheduler = ("euler", "beta")
            elif recipe_id == "krea2":
                sampler_name, scheduler = ("euler_ancestral", "beta")
            elif recipe_id == "z_image":
                ms_id = next_id()
                graph[ms_id] = {"class_type": "ModelSamplingAuraFlow", "inputs": {"model": model_ref, "shift": 3.0}}
                model_ref = [ms_id, 0]
                sampler_name, scheduler = ("dpmpp_2m_sde", "beta")
            elif recipe_id == "qwen_image":
                ms_id = next_id()
                graph[ms_id] = {"class_type": "ModelSamplingAuraFlow", "inputs": {"model": model_ref, "shift": 3.1}}
                model_ref = [ms_id, 0]
                sampler_name, scheduler = ("euler", "simple")
            else:
                sampler_name, scheduler = ("euler", "simple")

            samp_id = next_id()
            graph[samp_id] = {
                "class_type": "KSampler",
                "inputs": {
                    "model": model_ref,
                    "positive": [pos_id, 0],
                    "negative": [neg_id, 0],
                    "latent_image": [lat_id, 0],
                    "seed": seed,
                    "steps": steps,
                    "cfg": cfg,
                    "sampler_name": sampler_name,
                    "scheduler": scheduler,
                    "denoise": 1.0,
                },
            }

        dec_id = next_id()
        graph[dec_id] = {"class_type": "VAEDecode", "inputs": {"samples": [samp_id, 0], "vae": vae_ref}}
        save_src = [dec_id, 0]

    if "easy cleanGpuUsed" in avail_nodes:
        cln_id = next_id()
        graph[cln_id] = {"class_type": "easy cleanGpuUsed", "inputs": {"anything": save_src}}
        save_src = [cln_id, 0]

    save_id = next_id()
    graph[save_id] = {
        "class_type": "SaveImage",
        "inputs": {"images": save_src, "filename_prefix": prefix},
    }

    for node_id, node in graph.items():
        ct = node.get("class_type", "")
        if ct not in SAFE_NODE_WHITELIST:
            raise RuntimeError(f"安全校验拦截了非白名单节点: {ct} (#{node_id})")

    meta = {
        "recipe_id": recipe_id,
        "recipe_name": rec["name"],
        "preset_id": chosen_preset["id"] if chosen_preset else "",
        "preset_name": chosen_preset["name"] if chosen_preset else "",
        "model_name": chosen_model,
        "width": width,
        "height": height,
        "steps": steps,
        "cfg": cfg,
        "seed": seed,
        "prompt": prompt_text,
        "negative": negative_text,
        "loras": [{"name": n, "strength": s} for n, s in selected_loras],
    }
    return graph, meta
