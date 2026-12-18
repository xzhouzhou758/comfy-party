# ComfyParty · 开源分布式 ComfyUI 共享算力画室

让社区或小圈子里闲置的显卡安全地贡献 ComfyUI 生图与同机 Ollama 提示词扩写算力——**贡献者无需公网 IP、无需端口映射、无需强迫下载指定模型**，网页端可按模型自动派单或点名选择任意群友的显卡出图。

## 核心特性

1. **零强制下载 · 自动模型发现**：Worker 启动自动扫描本机已安装的 ComfyUI UNET / Checkpoint / CLIP / VAE / LoRA，自动点亮匹配的内置主流配方（首发内置 **MOSS 二次元 2.5D、MOSS 胶片写实、Krea2、Z-Image、Qwen-Image 2512、Flux.2 Klein、SDXL / Illustrious** 七大架构）。
2. **同机 Ollama 提示词扩写**：每个贡献节点可同时共享本机 Ollama，扩写与生图同机闭环不串台，扩写完成自动 `keep_alive: 0` 秒清显存。
3. **双端安全白名单底线**：网页端仅提交纯参数（绝不允许上传任意 ComfyUI 工作流 JSON）；Hub 由审核模板拼图，Worker 本机硬编码 `SAFE_NODE_WHITELIST` 二次审计并锁定输出目录，不暴露任何本地文件读取接口。
4. **主人绝对优先**：Worker 自动检测本机 ComfyUI 队列与 NVIDIA GPU 占用/显存余量，主人自己在画图或打游戏时自动让路，也支持节点主人随时远程暂停接单。
5. **零依赖单文件贡献端**：`worker/comfy_worker.py` 仅使用 Python 3.9+ 标准库（内置 RFC 6455 `ws://`/`wss://` 客户端），零 `pip install` 即可 30 秒上线。
6. **可插拔鉴权与子路径挂载**：支持 `none` / `token` / `proxy_header` / `remote_cookie` 四种鉴权模式，并全相对路径适配任意子路径（如 `/draw/`），可作为独立开源服务挂载到现有社区门户并复用主站登录态。

## 快速本地启动

### 1. 启动 Hub 中转服务
```bash
pip install -r hub/requirements.txt
python hub/app.py
```
浏览器打开 `http://127.0.0.1:18288/` 即可进入。

### 2. 接入你的显卡（Worker 贡献端，无需安装任何第三方包）
先检测本机已有模型能亮起哪些配方：
```bash
python worker/comfy_worker.py --check-models
```
一键接入 Hub：
```bash
python worker/comfy_worker.py --hub http://127.0.0.1:18288 --name "我的主力显卡"
```
接入线上站时，先在网页「贡献算力」生成一个专属密钥，然后带上 `--key "cpw_..."` 即可。

## Docker 部署（推荐用于大硬盘中转机）
```bash
cp .env.example .env
# 按需修改 .env 中的 AUTH_MODE / BASE_PATH / STORAGE_MAX_GB
docker compose up -d --build
```
参考 `deploy/openresty-xgf-draw.conf` 即可挂载到已有主站域名下的 `/draw/` 独立路径并强制校验主站登录态。

## 开源协议
MIT License
