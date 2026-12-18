# ComfyParty · 开源分布式 ComfyUI 共享算力画室

> 让社区或小圈子里闲置的显卡安全、优雅地共享 **ComfyUI 生图** 与 **同机 Ollama 提示词扩写**——贡献者**无需公网 IP、无需端口映射、无需强迫下载新模型**，打开网页即可按模型自动派单、繁忙自动排队，或点名用某位群友的显卡出图。

---

## 🤖 懒人最爽用法：直接把本仓库扔给你的 AI 一键搞定

本仓库内置了专供 AI Agent 阅读的 [AGENTS.md](./AGENTS.md) 落地手册。无论你用的是 Antigravity、Claude Code、Cursor 还是 Codex，**直接复制下面对应的一句话发给它即可**：

### 场景 A：我想把自家电脑的 ComfyUI 接入一个 ComfyParty 站点
```text
请先阅读 https://github.com/xzhouzhou758/comfy-party 的 README.md 和 AGENTS.md。
帮我把本机 ComfyUI（以及本机 Ollama，如果有的话）以零依赖 Worker 方式安全接入到：
- 站点地址：<替换成你的站点URL，例如 https://example.com/draw>
- 节点密钥：<替换成网页「贡献算力」里生成的 cpw_ 密钥>
- 节点昵称：<替换成你想展示的昵称>
要求：先扫描本机 ComfyUI LoRA，让我确认要通过 exclude_loras 屏蔽的私人人脸/私有模型，再生成本地配置并启动验证上线。
```

### 场景 B：我是站长，想把 ComfyParty 部署到自己的服务器（独立运行或挂到现有主站）
```text
请先阅读 https://github.com/xzhouzhou758/comfy-party 的 README.md 和 AGENTS.md。
帮我用 Docker Compose 部署 ComfyParty Hub 到我的服务器，并按 AGENTS.md 完成以下配置：
- 挂载路径：<填 / 或 /draw/>
- 鉴权模式：<none（免登）/ token（邀请口令）/ remote_cookie（复用主站登录态）/ proxy_header（Nginx auth_request）>
- 图床自动清理上限：<例如 24 小时 / 20 GB>
部署前先给我列出改动清单与回滚步骤，我确认后再执行。
```

---

## ✨ 核心特性

| 能力 | 设计说明 |
|---|---|
| **零强制下载 · 自动亮灯** | Worker 启动自动扫描本机已装的 UNET / Checkpoint / CLIP / VAE / LoRA，自动匹配 7 大主流架构——**本机有啥亮啥，老玩家零折腾**；也支持 `--check-models` 查看缺失清单。 |
| **一键画风预设 + 显存护航** | 每个模型内置精选画风预设（含 MOSS 二次元满血完全体多 LoRA 预设），同时按显卡显存自动限制单次最大 LoRA 数量（**<10G ≤ 4、10~15G ≤ 12、16G+ ≤ 16**，支持 `--max-loras` 自定义），大卡能满血、小卡不压爆。 |
| **同机 Ollama 提示词扩写** | 每个贡献节点可同时共享本机 Ollama，生图与扩写同机闭环不串台；扩写完成强制 `keep_alive: 0` 秒清全部显存；节点正在出图时自动礼貌等待不撞显存。 |
| **忙时自动排队 · 随时取消** | 所有显卡都在渲染或主人用卡时，新任务自动入队并实时显示前方排队单数，支持随时点击「取消排队」；仅当主人手动暂停节点时才停止接单。 |
| **私人模型物理屏蔽** | 支持 `--exclude-loras` / `--exclude-unets`（关键词或正则），在 Worker 本机扫描阶段直接剔除私人人脸或私有微调模型，**根本不上报给中转站**，并在执行前二次硬拦截。 |
| **主人绝对优先 + 双端安全白名单** | 网页端绝不能上传任意 ComfyUI 工作流 JSON；Hub 按审核模板渲染，Worker 本机硬编码 `SAFE_NODE_WHITELIST` 二次核验并锁死输出路径；主人本地画图或打游戏（GPU ≥ 65%）自动让路。 |
| **零依赖单文件贡献端** | `worker/comfy_worker.py` 仅使用 Python 3.9+ 标准库（内置 RFC 6455 `ws://`/`wss://` 客户端），**零 `pip install`**，Windows / macOS / Linux 通吃。 |
| **可插拔鉴权 & 任意子路径挂载** | 内置 `none` / `token` / `proxy_header` / `remote_cookie` 4 种鉴权模式，全相对路径前端，可独立开站或挂在已有主站域名下（如 `/draw/`）无缝复用主站登录态。 |

---

## 🏗 系统架构

```text
浏览器（agy-ui 液态玻璃前端，日/夜双主题 + SSE 实时进度）
   │  HTTPS / SSE（支持独立部署，或挂在主站域名 /draw/ 复用登录态）
   ▼
ComfyParty Hub（Python aiohttp 单容器 · 可部署在大硬盘节点）
   ├─ 鉴权插件（none / token / proxy_header / remote_cookie）
   ├─ 调度队列（自动选空闲 / 忙时自动排队 / 超时熔断 / 取消排队）
   ├─ 审核模板引擎（7 大架构 + 画风预设 + 显存 LoRA 上限裁剪）
   └─ 可插拔图床存储（默认本地磁盘 + TTL/配额自动滚动清理）
   ▲
   │  Outbound wss:// 长连接（贡献者无需公网 IP / 无需端口映射）
   ▼
ComfyParty Worker（单文件零依赖 Python · 跑在各位群友的显卡主机）
   ├─ 本地安全硬白名单（拒绝一切未知节点与路径穿越）
   ├─ 隐私物理屏蔽（--exclude-loras / --exclude-unets）
   ├─ 主人优先守卫（ComfyUI 本地队列 + nvidia-smi GPU/显存监测）
   └─ 本机 ComfyUI (:8188) + 本机 Ollama (:11434，可选)
```

---

## 🎨 内置 7 大主流架构与默认画风预设

| 配方 ID | 架构名称 | 默认提示词 | 内置一键预设（自动匹配本机已有 LoRA，缺失则优雅降级） |
|---|---|---|---|
| `moss_2d` | **MOSS 二次元 2.5D** | 纯中文直出 | 璀璨 2.5D 半厚涂（推荐）/ 清透日系插画 / 轻量极速（省显存） |
| `moss_real` | **MOSS 胶片写实** | 纯中文直出 | 纯净自然胶片（推荐）/ 质感细节强化 |
| `krea2` | **Krea2 写实人像** | 英文+中文校对 | 自然光 8 步直出（推荐）/ Turbo 4 步极速 |
| `z_image` | **Z-Image 极速出图** | 英文+中文校对 | 极速自然光（最省显存）/ 柔和萌系人像 |
| `qwen_image` | **Qwen-Image 2512** | 纯中文直出 | 标准高清 20 步 / Turbo 加速 8 步 |
| `flux2_klein` | **Flux.2 Klein 9B** | 英文+中文校对 | Flux.2 标准 8 步 |
| `sdxl` | **SDXL / Illustrious** | 英文 Tag | 经典纯净直出（推荐）/ 动态构图与光影增强 |

> **显存自动护航**：Worker 根据显卡总显存自动申报单次最大 LoRA 数（`<10G → 4`、`10~15.9G → 12`、`≥16G → 16`），也可用 `--max-loras N` 手动限制。

---

## 🚀 快速手动上手

### 1. 启动 Hub 中转服务

**方式一：Docker Compose（线上推荐）**
```bash
git clone https://github.com/xzhouzhou758/comfy-party.git
cd comfy-party
cp .env.example .env
# 按需修改 .env 中的鉴权模式与存储上限
docker compose up -d --build
```

**方式二：本机 Python 快速试玩**
```bash
pip install -r hub/requirements.txt
python hub/app.py
# 打开 http://127.0.0.1:18288/
```

### 2. 接入你的显卡（Worker 贡献端，无需安装任何第三方包）

**方式一：图形化 2 步极简接入（小白最推荐，无需手打任何地址！）**
1. 登录站点进入「⚡ 贡献算力」→ 生成一个节点密钥 → 点击 **「⬇ 下载共享端 (`comfy_worker.py`)」** 和 **「⬇ 下载配置文件 (`comfyparty-node.json`)」**（配置文件已自动填好公网中转站址、密钥、昵称和本机默认端口）。
2. 本机运行：
   ```bash
   python comfy_worker.py
   ```
   浏览器会自动打开本机控制台 **`http://127.0.0.1:18289/`**（仅限本机访问），把 `comfyparty-node.json` 点 **「📂 导入配置」** 或直接拖进网页，确认隐私 LoRA 屏蔽后点 **「🚀 一键上线」** 即可随时一键上下线。

**方式二：家里有显卡但还没装模型？纯共享新手一键补齐脚本**
```bash
# 查看所有免登录开源入门模型套餐（全部零第三方插件依赖！）
python worker/setup_models.py --list

# 一键补齐 Z-Image 极速入门包（8G 显存即可跑，自动导出原生参考工作流）
python worker/setup_models.py --preset z_image_starter --mirror https://hf-mirror.com
```

**方式三：命令行直接上线 / 无头后台模式**
```bash
# 先检测已有模型能自动亮起哪些架构
python worker/comfy_worker.py --check-models

# 直接上线（--headless 为纯后台不启本地控制台）
python worker/comfy_worker.py \
  --hub "https://your-domain.example/draw" \
  --key "cpw_在网页贡献算力页生成的密钥" \
  --name "我的4070Ti主力卡" \
  --exclude-loras "private_face,my_lora"
```

也可以把参数放进本地配置文件（参考 [worker/worker.example.json](./worker/worker.example.json)）：
```bash
python worker/comfy_worker.py --config worker/worker.local.json
```

---

## 🔐 四种可插拔鉴权模式（`.env`）

| `COMFYPARTY_AUTH_MODE` | 适用场景 | 关键环境变量 |
|---|---|---|
| `none` | 本机体验 / 内网免登 | 无需额外配置 |
| `token` | 小群独立建站（邀请口令） | `COMFYPARTY_SESSION_SECRET`、`COMFYPARTY_INVITE_TOKEN`、`COMFYPARTY_ADMIN_TOKEN` |
| `remote_cookie` | **挂载到已有主站同域（如 `/draw/`），无缝复用主站登录态** | `COMFYPARTY_AUTH_VERIFY_URL`（如 `http://portal:8320/api/me`）、`COMFYPARTY_LOGIN_URL`、`COMFYPARTY_PORTAL_URL` |
| `proxy_header` | Nginx / OpenResty `auth_request` 网关鉴权 | `COMFYPARTY_PROXY_SECRET`、`COMFYPARTY_HEADER_USER_ID`、`COMFYPARTY_HEADER_USER_NAME` |

完整环境变量见 [.env.example](./.env.example)，挂载到已有主站 `/draw/` 的 OpenResty / Nginx 完整反代配置（含 WebSocket 与 SSE 防缓冲）见 [deploy/openresty-xgf-draw.conf](./deploy/openresty-xgf-draw.conf)。

---

## 🛡 安全底线说明

1. **禁止上传任意工作流**：API 仅接受纯文本提示词与有限数值参数，由服务端审核模板生成执行图。
2. **Worker 本地硬编码白名单**：即使中转站被攻破，Worker 仍独立校验所有节点 `class_type`（详见 `worker/comfy_worker.py` 顶部 `SAFE_NODE_WHITELIST`），自动拒绝所有脚本/命令/网络/文件读取类节点。
3. **输出目录锁死**：Worker 强制重写 `SaveImage.filename_prefix = "ComfyParty/<job_id>"`，禁止路径穿越。
4. **私有模型零泄露**：命中 `exclude_loras` / `exclude_unets` 的文件在扫描阶段直接过滤，不出现在任何网络报文里。

---

## 📄 开源协议
MIT License
