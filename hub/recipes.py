"""Built-in audited ComfyUI model recipes, auto-discovery matching, and safe workflow builder.

Security contract:
  - Web clients NEVER submit raw ComfyUI workflow JSON.
  - Hub builds graphs strictly from audited recipes using SAFE_NODE_WHITELIST.
  - Every model/CLIP/VAE/LoRA filename MUST come from the Worker's own reported inventory.
  - Workers independently re-validate every class_type against SAFE_NODE_WHITELIST.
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
        "lora_hint_patterns": [r"moss", r"sft", r"2d", r"anime"],
        "auto_turbo_lora_patterns": [r"moss.*4step", r"moss_image_sft_4step"],
        "starter_hint": {
            "unet": "PornMaster_Moss_SFT_Turbo_V2_int8_convrot.safetensors (Civitai / MOSS-Image)",
            "clip": "qwen3.5_9b_int8_convrot.safetensors (CLIP type: moss_image)",
            "vae": "flux2-vae.safetensors",
            "lora": "moss_image_sft_4step_v2.0.safetensors (可选加速，HF akhaliq/MOSS-Image-SFT-4-steps)",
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
        "lora_hint_patterns": [r"moss"],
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
        "lora_hint_patterns": [r"krea", r"k2"],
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
        "lora_hint_patterns": [r"zib", r"moody", r"z[-_]?image"],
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
        "lora_hint_patterns": [r"qwen"],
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
        "lora_hint_patterns": [r"illustrious", r"ilus", r"pony", r"sdxl", r"noob"],
        "starter_hint": {
            "checkpoint": "任意 SDXL / Illustrious / Pony .safetensors 底模（放在 models/checkpoints/）",
        },
    },
]

RECIPE_MAP: dict[str, dict[str, Any]] = {r["id"]: r for r in RECIPE_CATALOG}


def _match_ranked(candidates: list[str], patterns: list[str]) -> list[str]:
    """Return matching filenames ordered by pattern priority (deduplicated)."""
    out: list[str] = []
    seen: set[str] = set()
    for pat in patterns:
        rx = re.compile(pat, re.I)
        for name in candidates:
            if name not in seen and rx.search(name):
                out.append(name)
                seen.add(name)
    return out


def match_inventory(
    inventory: dict[str, Any],
    allowed_recipes: Optional[list[str]] = None,
) -> list[dict[str, Any]]:
    """Inspect a Worker's ComfyUI inventory and return all ready recipes + matched models."""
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
                    "auto_lora": None,
                    "has_spectrum": False,
                }
            )
            continue

        # Diffusion UNET + CLIP + VAE architecture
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

        auto_loras = _match_ranked(loras, rec.get("auto_turbo_lora_patterns") or [])
        hint_loras = _match_ranked(loras, rec.get("lora_hint_patterns") or [])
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
                "auto_lora": auto_loras[0] if auto_loras else None,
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
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Build a strictly whitelisted ComfyUI API workflow graph from pure parameters.

    Returns (workflow_graph, resolved_meta).
    """
    rec = RECIPE_MAP.get(recipe_id)
    if not rec:
        raise ValueError(f"未知的模型配方: {recipe_id}")

    avail_nodes: set[str] = set(worker_inventory.get("nodes") or [])
    avail_loras: set[str] = set(worker_inventory.get("loras") or [])

    prompt_text = str(params.get("prompt") or "").strip()
    if not prompt_text:
        raise ValueError("提示词不能为空")
    if len(prompt_text) > 4000:
        prompt_text = prompt_text[:4000]

    negative_text = str(params.get("negative") if params.get("negative") is not None else rec.get("default_negative", "")).strip()[:2000]
    width = _clamp_dim(params.get("width"), rec["default_width"])
    height = _clamp_dim(params.get("height"), rec["default_height"])
    steps = max(rec["min_steps"], min(rec["max_steps"], int(params.get("steps") or rec["default_steps"])))
    seed = int(params.get("seed") or 0)
    if seed <= 0:
        import random

        seed = random.randint(1, 2_000_000_000)

    cfg = float(params.get("cfg") if params.get("cfg") is not None else rec["default_cfg"])
    cfg = max(1.0, min(12.0, round(cfg, 2)))

    # Validate chosen base model against Worker's own matched list
    allowed_models: list[str] = worker_match.get("models") or []
    chosen_model = str(params.get("model_name") or "").strip()
    if not chosen_model or chosen_model not in allowed_models:
        chosen_model = worker_match["default_model"]

    # Validate up to 3 user-selected LoRAs against Worker's real LoRA list
    selected_loras: list[tuple[str, float]] = []
    raw_loras = params.get("loras") or []
    if isinstance(raw_loras, list):
        for item in raw_loras[:3]:
            if not isinstance(item, dict):
                continue
            lname = str(item.get("name") or "").strip()
            if lname and lname in avail_loras:
                st = max(-1.5, min(2.0, float(item.get("strength", 0.75))))
                selected_loras.append((lname, round(st, 2)))

    prefix = f"ComfyParty/{job_id}"
    graph: dict[str, Any] = {}
    nid = 10

    def next_id() -> str:
        nonlocal nid
        nid += 1
        return str(nid)

    # ---- Case 1: SDXL / Illustrious Checkpoint ----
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

    # ---- Case 2: Modern UNET + CLIP + VAE (MOSS / Krea2 / Z-Image / Qwen-Image / Flux2) ----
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

        # Auto-attach MOSS SFT 4-step LoRA when available and not already selected
        auto_lora = worker_match.get("auto_lora")
        if recipe_id == "moss_2d" and auto_lora and auto_lora in avail_loras:
            if not any(x[0] == auto_lora for x in selected_loras):
                selected_loras.insert(0, (auto_lora, 0.75))

        for lname, st in selected_loras:
            lid = next_id()
            graph[lid] = {
                "class_type": "LoraLoaderModelOnly",
                "inputs": {"model": model_ref, "lora_name": lname, "strength_model": st},
            }
            model_ref = [lid, 0]

        # Positive / Negative conditioning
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

        # Latent image node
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

        # Sampling per family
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
                graph[ms_id] = {
                    "class_type": "ModelSamplingAuraFlow",
                    "inputs": {"model": model_ref, "shift": 5.0},
                }
                model_ref = [ms_id, 0]
                sampler_name, scheduler = ("euler", "beta")
            elif recipe_id == "krea2":
                sampler_name, scheduler = ("euler_ancestral", "beta")
            elif recipe_id == "z_image":
                ms_id = next_id()
                graph[ms_id] = {
                    "class_type": "ModelSamplingAuraFlow",
                    "inputs": {"model": model_ref, "shift": 3.0},
                }
                model_ref = [ms_id, 0]
                sampler_name, scheduler = ("dpmpp_2m_sde", "beta")
            elif recipe_id == "qwen_image":
                ms_id = next_id()
                graph[ms_id] = {
                    "class_type": "ModelSamplingAuraFlow",
                    "inputs": {"model": model_ref, "shift": 3.1},
                }
                model_ref = [ms_id, 0]
                sampler_name, scheduler = ("euler", "simple")
            else:  # flux2_klein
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

    # Final safety audit on Hub side
    for node_id, node in graph.items():
        ct = node.get("class_type", "")
        if ct not in SAFE_NODE_WHITELIST:
            raise RuntimeError(f"安全校验拦截了非白名单节点: {ct} (#{node_id})")

    meta = {
        "recipe_id": recipe_id,
        "recipe_name": rec["name"],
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
