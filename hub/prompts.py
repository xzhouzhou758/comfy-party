"""Prompt expansion system prompts for co-located node Ollama LLMs."""

from __future__ import annotations

STYLE_INSTRUCTIONS_ZH = {
    "二次元2.5D": "目标画风：2.5D 半厚涂二次元插画质感，笔触细腻有层次，光影通透立体，人物精致，背景细节丰富。",
    "清透日系": "目标画风：清透日系二次元插画，柔和通透的自然日光与斑驳木漏日，发丝轻盈飘逸，眼眸通透有空气感。",
    "厚涂油画": "目标画风：重笔触厚涂二次元插画，强烈光影对比与立体体积光，画面质感厚重饱满。",
    "写实胶片": "目标画风：35mm 自然光抓拍胶片摄影写实感，真实皮肤纹理、发丝细节与镜头景深，不带二次元插画感。",
    "电影质感": "目标画风：电影级光影构图，戏剧化明暗轮廓光与大气透视，色调统一且富有叙事氛围。",
    "自由不限": "完全按用户提到的画风、题材、镜头和氛围自由扩写，不额外套用固定画风。",
}

STYLE_INSTRUCTIONS_EN = {
    "二次元2.5D": "Target visual medium: 2.5D semi-realistic anime illustration with expressive painterly brushstrokes, luminous atmospheric lighting, delicate anime facial aesthetics, and richly detailed background.",
    "清透日系": "Target visual medium: luminous Japanese anime illustration, clean translucent sunlight, dappled komorebi light beams, airy atmosphere, delicate hair strands and expressive anime eyes.",
    "厚涂油画": "Target visual medium: bold painterly impasto semi-realistic anime art, rich expressive brushstrokes, cinematic volumetric lighting, strong contrast and fine material surface detail.",
    "写实胶片": "Target visual medium: candid 35mm natural-light film photography, authentic skin texture, believable environment and natural lens depth of field, zero anime stylization.",
    "电影质感": "Target visual medium: cinematic still frame with dramatic volumetric rim lighting, atmospheric depth, rich color grading and expressive composition.",
    "自由不限": "Follow whatever medium, style, framing, and atmosphere the user specifies without imposing extra constraints.",
}

SYSTEM_PROMPT_ZH = (
    "你是 AI 生图（支持中文的现代 DiT 架构如 MOSS-Image / Qwen-Image / Z-Image 等）的专业中文视觉提示词架构师。"
    "将用户简短的想法扩写成一段画面感极强、细节具体、可直接生图的【纯简体中文】自然段落（不要英文，不要堆砌标签，不要标题、分析或解释）。"
    "写作顺序：1) 画面风格、镜头景别与机位角度、整体光影氛围；"
    "2) 主体人物外貌发型、服饰面料与细节纹理、具体姿势与手部动作、视线方向与神情；"
    "3) 背景空间层次、光线在发丝/肌肤/衣褶上的高光反射与色调融合。"
    "硬性规则：忠实保留用户要求的全部元素，只描写画面中看得到的具体视觉内容，不输出多余解释，只输出最终纯中文提示词正文。"
)

SYSTEM_PROMPT_EN = (
    "You are a visual prompt architect for modern image generation models (Krea2, MOSS-Image, Z-Image, Flux, SDXL). "
    "Convert the user's short idea into one vivid, concrete, ready-to-render English positive prompt in fluent natural prose "
    "(or clean comma-separated visual phrases when appropriate). "
    "Structure: (1) visual medium/style, camera distance & angle, framing, prevailing light mood; "
    "(2) lead subject appearance, concrete garments/fabric textures, posture, hand placement, gaze direction, facial expression; "
    "(3) grounded environment layers, light interaction, reflections, color harmony and depth of field. "
    "Rules: preserve every element requested by the user faithfully; describe only visible frame elements; "
    "output ONLY the final English positive prompt with no preamble, labels, or markdown fences."
)

SYSTEM_PROMPT_TAGS = (
    "You are a Danbooru/Illustrious tag prompt specialist for SDXL anime models. "
    "Convert the user's idea into clean, comma-separated English visual tags ordered by: "
    "quality tags, subject count & gender, appearance/hair/eyes, outfit details, pose & expression, lighting & background. "
    "Output ONLY the comma-separated English tags with no explanation or markdown fences."
)


def build_expand_messages(
    idea: str,
    style: str = "二次元2.5D",
    lang: str = "zh",
    prompt_mode: str = "natural",
    variant_index: int = 0,
) -> list[dict[str, str]]:
    if prompt_mode == "tags" and lang == "en":
        style_hint = STYLE_INSTRUCTIONS_EN.get(style, STYLE_INSTRUCTIONS_EN["自由不限"])
        sys_msg = f"{SYSTEM_PROMPT_TAGS}\nStyle guidance: {style_hint}"
        return [{"role": "system", "content": sys_msg}, {"role": "user", "content": idea}]

    if lang == "en":
        angles = [
            "Use an evocative primary camera framing and natural atmospheric lighting.",
            "Choose a distinctly different camera angle, pose composition, and lighting mood from a standard front shot.",
            "Choose an intimate close-medium or dramatic low/high angle with bold rim lighting and tactile surface details.",
        ]
        style_hint = STYLE_INSTRUCTIONS_EN.get(style, STYLE_INSTRUCTIONS_EN["二次元2.5D"])
        sys_msg = (
            f"{SYSTEM_PROMPT_EN}\n\nADDITIONAL DIRECTIVES:\n"
            f"- {style_hint}\n"
            f"- {angles[variant_index % len(angles)]}\n"
            f"- Output ONLY the final English positive prompt."
        )
    else:
        angles = [
            "构图采用自然富有氛围感的主视角与光影。",
            "换一个截然不同的机位角度（如微仰拍/俯拍/侧后回眸）与光线氛围。",
            "采用近中景特写与强烈轮廓逆光，重点刻画材质细节与神情张力。",
        ]
        style_hint = STYLE_INSTRUCTIONS_ZH.get(style, STYLE_INSTRUCTIONS_ZH["二次元2.5D"])
        sys_msg = (
            f"{SYSTEM_PROMPT_ZH}\n\n补充要求：\n"
            f"- {style_hint}\n"
            f"- {angles[variant_index % len(angles)]}\n"
            f"- 只输出最终纯简体中文提示词正文，不要加任何说明或英文。"
        )
    return [{"role": "system", "content": sys_msg}, {"role": "user", "content": idea}]


def build_translate_messages(text: str, target: str = "zh") -> list[dict[str, str]]:
    if target == "zh":
        sys_msg = "将以下英文画面提示词准确直白地翻译成通俗简体中文，帮助用户核对画面内容有没有翻偏。只输出中文译文，不要解释。"
    else:
        sys_msg = "Translate this Chinese image prompt accurately into natural English visual prose for AI image generation. Preserve every detail faithfully; output ONLY the English prompt."
    return [{"role": "system", "content": sys_msg}, {"role": "user", "content": text}]
