#!/usr/bin/env python3
"""ComfyParty 新手纯共享一键模型与原生工作流配置脚本（零第三方依赖）.

适用人群：家里有闲置显卡、刚装好 ComfyUI 但还没有模型或工作流的贡献者。
特点：
  - 纯 Python 3.9+ 标准库（零 pip install），优先调用系统 curl 支持断点续传
  - 全部采用免登录、公开开源的 HuggingFace 官方/Comfy-Org 模型直链
  - 支持国内镜像加速（--mirror https://hf-mirror.com）
  - 下载后自动校验 .safetensors 文件头，防止误下成 HTML 报错页
  - 自动导出纯原生 ComfyUI 测试工作流 JSON 到 user/default/workflows/（零第三方插件依赖）

用法示例：
  python setup_models.py                                                # 交互式菜单引导
  python setup_models.py --list                                         # 查看全部入门套餐
  python setup_models.py --preset z_image_starter --mirror https://hf-mirror.com --yes
  python setup_models.py --preset z_image_int8 --comfy-dir "D:\\ComfyUI" --dry-run
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import struct
import subprocess
import sys
import urllib.request
from pathlib import Path
from typing import Any, Optional

DEFAULT_HF_HOST = "https://huggingface.co"

STARTER_PRESETS: dict[str, dict[str, Any]] = {
    "z_image_starter": {
        "name": "Z-Image Turbo 标准入门包（⭐ 首推纯共享 · 8G~12G 显存 · 零插件 9 步极速）",
        "vram": "8G+",
        "recipe_id": "z_image",
        "files": [
            {
                "repo": "Comfy-Org/z_image_turbo",
                "remote": "split_files/diffusion_models/z_image_turbo_bf16.safetensors",
                "subdir": "models/diffusion_models",
                "filename": "z_image_turbo_bf16.safetensors",
            },
            {
                "repo": "Comfy-Org/z_image_turbo",
                "remote": "split_files/text_encoders/qwen_3_4b_fp8_mixed.safetensors",
                "subdir": "models/text_encoders",
                "filename": "qwen_3_4b_fp8_mixed.safetensors",
            },
            {
                "repo": "Comfy-Org/z_image_turbo",
                "remote": "split_files/vae/ae.safetensors",
                "subdir": "models/vae",
                "filename": "ae.safetensors",
            },
        ],
    },
    "z_image_int8": {
        "name": "Z-Image Turbo INT8 轻量包（6G~8G 低显存友好 · 体积更小 · 零插件）",
        "vram": "6G+",
        "recipe_id": "z_image",
        "files": [
            {
                "repo": "Comfy-Org/z_image_turbo",
                "remote": "split_files/diffusion_models/z_image_turbo_int8_convrot.safetensors",
                "subdir": "models/diffusion_models",
                "filename": "z_image_turbo_int8_convrot.safetensors",
            },
            {
                "repo": "Comfy-Org/z_image_turbo",
                "remote": "split_files/text_encoders/qwen_3_4b_fp8_mixed.safetensors",
                "subdir": "models/text_encoders",
                "filename": "qwen_3_4b_fp8_mixed.safetensors",
            },
            {
                "repo": "Comfy-Org/z_image_turbo",
                "remote": "split_files/vae/ae.safetensors",
                "subdir": "models/vae",
                "filename": "ae.safetensors",
            },
        ],
    },
    "qwen_image_starter": {
        "name": "Qwen-Image 2512 中文直出包（12G+ 显存 · 中文与画面文字极强 · 零插件）",
        "vram": "12G+",
        "recipe_id": "qwen_image",
        "files": [
            {
                "repo": "Comfy-Org/Qwen-Image_ComfyUI",
                "remote": "split_files/diffusion_models/qwen_image_2512_fp8_e4m3fn.safetensors",
                "subdir": "models/diffusion_models",
                "filename": "qwen_image_2512_fp8_e4m3fn.safetensors",
            },
            {
                "repo": "Comfy-Org/Qwen-Image_ComfyUI",
                "remote": "split_files/text_encoders/qwen_2.5_vl_7b_fp8_scaled.safetensors",
                "subdir": "models/text_encoders",
                "filename": "qwen_2.5_vl_7b_fp8_scaled.safetensors",
            },
            {
                "repo": "Comfy-Org/Qwen-Image_ComfyUI",
                "remote": "split_files/vae/qwen_image_vae.safetensors",
                "subdir": "models/vae",
                "filename": "qwen_image_vae.safetensors",
            },
        ],
    },
    "sdxl_starter": {
        "name": "SDXL 1.0 单文件通用包（8G+ 显存 · 仅 1 个 Checkpoint 文件即可开画）",
        "vram": "8G+",
        "recipe_id": "sdxl",
        "files": [
            {
                "repo": "stabilityai/stable-diffusion-xl-base-1.0",
                "remote": "sd_xl_base_1.0.safetensors",
                "subdir": "models/checkpoints",
                "filename": "sd_xl_base_1.0.safetensors",
            },
        ],
    },
}


def verify_safetensors(path: Path) -> tuple[bool, str]:
    if not path.is_file():
        return False, "文件不存在"
    sz = path.stat().st_size
    if sz < 1024 * 1024:
        return False, f"体积过小 ({sz} bytes)，可能下载失败"
    try:
        with path.open("rb") as f:
            hdr_len = struct.unpack("<Q", f.read(8))[0]
            if hdr_len <= 0 or hdr_len > 64 * 1024 * 1024:
                return False, "safetensors 头部长度异常（可能是 HTML 错误页）"
            hdr = json.loads(f.read(hdr_len).decode("utf-8"))
            if not isinstance(hdr, dict) or len(hdr) == 0:
                return False, "safetensors 头部 JSON 为空"
        return True, f"校验通过 ({round(sz / (1024**3), 2)} GB)"
    except Exception as exc:
        return False, f"safetensors 头部解析失败: {exc}"


def detect_comfy_dirs() -> list[Path]:
    found: list[Path] = []
    home = Path.home()
    candidates = [
        Path.cwd(),
        Path.cwd() / "ComfyUI",
        home / "ComfyUI",
        home / "AppData" / "Local" / "Comfy-Desktop" / "ComfyUI-Installs" / "ComfyUI" / "ComfyUI",
        home / "Documents" / "ComfyUI",
        Path("/opt/ComfyUI"),
    ]
    for c in candidates:
        if (c / "models").is_dir() and ((c / "main.py").is_file() or (c / "models" / "checkpoints").is_dir()):
            rc = c.resolve()
            if rc not in found:
                found.append(rc)
    return found


def build_reference_workflow(preset_key: str) -> dict[str, Any]:
    """Generate a pure-native ComfyUI API workflow JSON so newcomers can test locally too."""
    p = STARTER_PRESETS[preset_key]
    rid = p["recipe_id"]
    files = p["files"]

    if rid == "sdxl":
        return {
            "1": {"class_type": "CheckpointLoaderSimple", "inputs": {"ckpt_name": files[0]["filename"]}},
            "2": {"class_type": "CLIPTextEncode", "inputs": {"clip": ["1", 1], "text": "masterpiece, best quality, sunny lakeside pavilion at golden hour, scenic illustration"}},
            "3": {"class_type": "CLIPTextEncode", "inputs": {"clip": ["1", 1], "text": "worst quality, low quality, blurry, watermark"}},
            "4": {"class_type": "EmptyLatentImage", "inputs": {"width": 1024, "height": 1024, "batch_size": 1}},
            "5": {"class_type": "KSampler", "inputs": {"model": ["1", 0], "positive": ["2", 0], "negative": ["3", 0], "latent_image": ["4", 0], "seed": 42, "steps": 24, "cfg": 5.5, "sampler_name": "euler_ancestral", "scheduler": "karras", "denoise": 1.0}},
            "6": {"class_type": "VAEDecode", "inputs": {"samples": ["5", 0], "vae": ["1", 2]}},
            "7": {"class_type": "SaveImage", "inputs": {"images": ["6", 0], "filename_prefix": "ComfyParty_Test/SDXL"}},
        }

    unet_name = files[0]["filename"]
    clip_name = files[1]["filename"]
    vae_name = files[2]["filename"]
    if rid == "z_image":
        return {
            "1": {"class_type": "UNETLoader", "inputs": {"unet_name": unet_name, "weight_dtype": "default"}},
            "2": {"class_type": "CLIPLoader", "inputs": {"clip_name": clip_name, "type": "lumina2", "device": "default"}},
            "3": {"class_type": "VAELoader", "inputs": {"vae_name": vae_name}},
            "4": {"class_type": "ModelSamplingAuraFlow", "inputs": {"model": ["1", 0], "shift": 3.0}},
            "5": {"class_type": "CLIPTextEncode", "inputs": {"clip": ["2", 0], "text": "Candid 35mm film portrait by a sunlit wooden cafe window, warm afternoon light, shallow depth of field"}},
            "6": {"class_type": "ConditioningZeroOut", "inputs": {"conditioning": ["5", 0]}},
            "7": {"class_type": "EmptyLatentImage", "inputs": {"width": 896, "height": 1280, "batch_size": 1}},
            "8": {"class_type": "KSampler", "inputs": {"model": ["4", 0], "positive": ["5", 0], "negative": ["6", 0], "latent_image": ["7", 0], "seed": 42, "steps": 9, "cfg": 1.0, "sampler_name": "dpmpp_2m_sde", "scheduler": "beta", "denoise": 1.0}},
            "9": {"class_type": "VAEDecode", "inputs": {"samples": ["8", 0], "vae": ["3", 0]}},
            "10": {"class_type": "SaveImage", "inputs": {"images": ["9", 0], "filename_prefix": "ComfyParty_Test/ZImage"}},
        }

    # qwen_image
    return {
        "1": {"class_type": "UNETLoader", "inputs": {"unet_name": unet_name, "weight_dtype": "default"}},
        "2": {"class_type": "CLIPLoader", "inputs": {"clip_name": clip_name, "type": "qwen_image", "device": "default"}},
        "3": {"class_type": "VAELoader", "inputs": {"vae_name": vae_name}},
        "4": {"class_type": "ModelSamplingAuraFlow", "inputs": {"model": ["1", 0], "shift": 3.1}},
        "5": {"class_type": "CLIPTextEncode", "inputs": {"clip": ["2", 0], "text": "雨夜霓虹东京街道，电影感暖蓝对比光影，精致写实摄影"}},
        "6": {"class_type": "CLIPTextEncode", "inputs": {"clip": ["2", 0], "text": "worst quality, low quality, blurry, watermark"}},
        "7": {"class_type": "EmptyLatentImage", "inputs": {"width": 1024, "height": 1344, "batch_size": 1}},
        "8": {"class_type": "KSampler", "inputs": {"model": ["4", 0], "positive": ["5", 0], "negative": ["6", 0], "latent_image": ["7", 0], "seed": 42, "steps": 20, "cfg": 3.5, "sampler_name": "euler", "scheduler": "simple", "denoise": 1.0}},
        "9": {"class_type": "VAEDecode", "inputs": {"samples": ["8", 0], "vae": ["3", 0]}},
        "10": {"class_type": "SaveImage", "inputs": {"images": ["9", 0], "filename_prefix": "ComfyParty_Test/QwenImage"}},
    }


def download_file(url: str, dest: Path) -> None:
    dest.parent.mkdir(parents=True, exist_ok=True)
    part = dest.with_suffix(dest.suffix + ".part")
    curl_bin = shutil.which("curl.exe") or shutil.which("curl")
    if curl_bin:
        cmd = [curl_bin, "-L", "--fail", "--retry", "3", "-C", "-", "-#", "-o", str(part), url]
        r = subprocess.run(cmd)
        if r.returncode != 0:
            raise RuntimeError(f"curl 下载失败 (exit={r.returncode})")
    else:
        print(f"  使用 Python 内置下载器拉取 {url} ...")
        req = urllib.request.Request(url, headers={"User-Agent": "ComfyParty-Setup/1.0"})
        with urllib.request.urlopen(req, timeout=60) as resp, part.open("wb") as out:
            total = int(resp.headers.get("Content-Length") or 0)
            done = 0
            while True:
                chunk = resp.read(1024 * 1024)
                if not chunk:
                    break
                out.write(chunk)
                done += len(chunk)
                if total > 0:
                    print(f"\r  进度: {done * 100 / total:.1f}% ({done // (1024*1024)}/{total // (1024*1024)} MB)", end="", flush=True)
            print()

    ok, msg = verify_safetensors(part)
    if not ok:
        part.unlink(missing_ok=True)
        raise RuntimeError(f"下载文件校验失败：{msg}")
    part.replace(dest)
    print(f"  [OK] {dest.name} -> {msg}")


def print_presets() -> None:
    print("=== ComfyParty 纯共享新手入门模型套餐（全部免登录开源直链，零第三方插件依赖）===\n")
    for idx, (k, p) in enumerate(STARTER_PRESETS.items(), 1):
        print(f"  {idx}. [{k}] {p['name']}")
        for f in p["files"]:
            print(f"       - {f['subdir']}/{f['filename']}  (HF: {f['repo']})")
    print()


def main() -> None:
    if hasattr(sys.stdout, "reconfigure"):
        try:
            sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass

    ap = argparse.ArgumentParser(description="ComfyParty 纯共享新手一键模型与参考工作流配置脚本")
    ap.add_argument("--preset", choices=list(STARTER_PRESETS.keys()), default="", help="指定要安装的入门模型套餐")
    ap.add_argument("--comfy-dir", default="", help="本机 ComfyUI 根目录路径（内含 models/ 目录）")
    ap.add_argument("--mirror", default="", help="HuggingFace 镜像地址（国内用户推荐 https://hf-mirror.com）")
    ap.add_argument("--list", action="store_true", help="仅列出所有入门套餐后退出")
    ap.add_argument("--dry-run", action="store_true", help="仅预览将下载的文件与目标路径，不实际下载")
    ap.add_argument("--export-workflow-only", action="store_true", help="仅导出原生参考工作流，不下载模型")
    ap.add_argument("--yes", action="store_true", help="跳过交互确认直接执行")
    args = ap.parse_args()

    if args.list:
        print_presets()
        return

    # 1. Pick preset
    preset_key = args.preset
    if not preset_key:
        print_presets()
        keys = list(STARTER_PRESETS.keys())
        raw = input(f"请选择要补齐的套餐编号 [1-{len(keys)}]（默认 1: z_image_starter）: ").strip()
        idx = int(raw) - 1 if raw.isdigit() and 1 <= int(raw) <= len(keys) else 0
        preset_key = keys[idx]

    preset = STARTER_PRESETS[preset_key]

    # 2. Pick HF mirror
    hf_host = (args.mirror or os.environ.get("HF_ENDPOINT") or "").strip().rstrip("/")
    if not hf_host and not args.yes and not args.dry_run and not args.export_workflow_only:
        use_mirror = input("是否使用国内 HuggingFace 镜像 https://hf-mirror.com 加速下载？[Y/n]: ").strip().lower()
        hf_host = "https://hf-mirror.com" if use_mirror in ("", "y", "yes") else DEFAULT_HF_HOST
    if not hf_host:
        hf_host = DEFAULT_HF_HOST

    # 3. Locate ComfyUI directory
    comfy_dir: Optional[Path] = Path(args.comfy_dir).expanduser().resolve() if args.comfy_dir else None
    if not comfy_dir:
        detected = detect_comfy_dirs()
        if detected:
            comfy_dir = detected[0]
            print(f"自动检测到本机 ComfyUI 目录：{comfy_dir}")
        elif not args.yes:
            raw_dir = input("未自动检测到 ComfyUI 目录，请输入 ComfyUI 根目录路径（内含 models/）: ").strip().strip('"')
            if raw_dir:
                comfy_dir = Path(raw_dir).expanduser().resolve()

    if not comfy_dir or not (comfy_dir / "models").is_dir():
        print(f"[错误] 找不到有效的 ComfyUI models/ 目录：{comfy_dir}")
        print("请通过 --comfy-dir 指定 ComfyUI 根目录路径，例如：python setup_models.py --comfy-dir \"D:\\ComfyUI\"")
        sys.exit(1)

    print(f"\n套餐: {preset['name']}")
    print(f"目标 ComfyUI: {comfy_dir}")
    print(f"下载源: {hf_host}\n")

    plan = []
    for f in preset["files"]:
        dest = comfy_dir / f["subdir"] / f["filename"]
        url = f"{hf_host}/{f['repo']}/resolve/main/{f['remote']}?download=true"
        ok, status_msg = verify_safetensors(dest)
        plan.append((f, dest, url, ok, status_msg))
        tag = "[已就绪·跳过]" if ok else "[待下载]"
        print(f"  {tag:12s} {dest}")
        if not ok:
            print(f"               ↳ {url}")

    wf_dir = comfy_dir / "user" / "default" / "workflows"
    wf_path = wf_dir / f"ComfyParty_{preset_key}_原生测试.api.json"
    print(f"  [导出工作流]   {wf_path}\n")

    if args.dry_run:
        print("(--dry-run 演练模式结束，未执行下载)")
        return

    if not args.yes and not args.export_workflow_only:
        go = input("确认开始补齐模型并导出参考工作流？[Y/n]: ").strip().lower()
        if go not in ("", "y", "yes"):
            print("已取消。")
            return

    if not args.export_workflow_only:
        for f, dest, url, ok, _ in plan:
            if ok:
                print(f"[跳过] {dest.name} 已存在且校验通过")
                continue
            print(f"\n[下载中] {dest.name} ...")
            download_file(url, dest)

    # Export native reference workflow
    wf_dir.mkdir(parents=True, exist_ok=True)
    wf_path.write_text(json.dumps(build_reference_workflow(preset_key), ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\n[完成] 已导出纯原生参考工作流：{wf_path}")
    print("提示：")
    print("  1. 如果 ComfyUI 正在运行，请在 ComfyUI 界面点一下刷新（或重启 ComfyUI）以加载新模型；")
    print("  2. 然后打开 http://127.0.0.1:18289/ 点「🔍 重扫」并点「🚀 一键上线」，即可开始共享算力！")


if __name__ == "__main__":
    main()
