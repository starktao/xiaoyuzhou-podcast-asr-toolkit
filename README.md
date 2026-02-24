# 小宇宙播客转写工具包

用于从小宇宙单集页面提取音频，调用 ASR + 说话人分离，输出可读的对话文本。

## 快速开始（推荐）

### 1) 一键启动

在项目根目录直接双击：

```bat
start_windows.bat
```

脚本会自动完成：

- 检查 Python / Node.js / npm
- 创建 `.venv`（首次运行）
- 安装后端依赖与前端依赖
- 启动后端（`http://127.0.0.1:8000`）
- 启动前端（`http://127.0.0.1:5173`）
- 自动打开浏览器

### 2) 页面内需要填写两项信息

1. **小宇宙播客单集 URL**
   - 在手机端小宇宙把单集“分享到微信”。
   - 在电脑浏览器中打开这个分享链接后，复制单集链接并粘贴到页面。
   - 原因：小宇宙网页端不支持像 App 那样直接检索全部内容，用分享链接最稳定。

2. **Qwen 模型 API Key（DashScope/百炼密钥）**
   - 打开：`https://bailian.console.aliyun.com/`
   - 进入“模型服务”里的“密钥管理”，复制你自己的 API Key。
   - 将该 Key 粘贴到前端页面，先点击“确认密钥”，再点击“开始处理”。

### 3) 停止服务

关闭两个终端窗口即可：

- `Xiaoyuzhou Backend`
- `Xiaoyuzhou Frontend`

---

## 项目包含内容

- `podcast_diarization_paraformer.py`
  - 主流程脚本：长音频转写 + 说话人分离 + 角色猜测
  - 默认模型：`fun-asr`
  - 输出任务状态、转写 JSON、角色映射 JSON、对话文本

- `podcast_diarization_paraformer_commented.py`
  - 主流程逐行注释版本，便于学习和二次开发

- `xiaoyuzhou_audio_info.py`
  - 从小宇宙单集页面提取元数据与 `audio_url`

- `qwen_asr_filetrans.py`
  - 仅做 ASR 的备选脚本（不做角色分离）

- `qwen_dialogue_reviewer.py`
  - 使用 Qwen 文本模型对说话人标签做二次审核（只给建议，不直接改原文件）

- `backend/`
  - FastAPI 后端服务，供前端调用

- `frontend-vue/`
  - Vue 前端页面（中文界面）

---

## 环境要求

- Python 3.10+
- Node.js 18+
- 可用的 DashScope/百炼 API Key
- 可访问小宇宙音频链接与 DashScope API 的网络环境

---

## 后端接口（供前端调用）

- `POST /api/podcast/process`
- `POST /api/auth/validate-key`
- `GET /api/health`

---

## 命令行使用（可选）

### 1) 提取音频信息

```bash
python xiaoyuzhou_audio_info.py "https://www.xiaoyuzhoufm.com/episode/<episode_id>?s=<token>" --json
```

### 2) 运行主流程（分角色）

```bash
python podcast_diarization_paraformer.py \
  --audio-info "audio_info_<episode_id>.json" \
  --interviewer-name "Interviewer" \
  --interviewee-name "Interviewee"
```

输出文件：

- `*_task.json`
- `*_transcript.json`
- `*_role_guess.json`
- `*_dialogue.txt`

### 3) 二次审核（可选）

```bash
python qwen_dialogue_reviewer.py \
  --dialogue-file "<your_dialogue_file>.txt" \
  --model qwen-plus
```

### 4) 仅 ASR 路径（可选）

```bash
python qwen_asr_filetrans.py --audio-info "audio_info_<episode_id>.json"
```

---

## 模型建议

在 `podcast_diarization_paraformer.py` 中已测试：

- `paraformer-v2`（先测试）
- `fun-asr`（后测试）

在播客场景下，`fun-asr` 的整体效果更好（尤其是角色切分稳定性与可读性），因此默认使用 `fun-asr`。

手动对比示例：

```bash
python podcast_diarization_paraformer.py --audio-info "audio_info_<episode_id>.json" --model paraformer-v2
python podcast_diarization_paraformer.py --audio-info "audio_info_<episode_id>.json" --model fun-asr
```

---

## 安全说明

- 不要把 API Key 写入源码并提交到仓库
- 优先使用环境变量（如 `DASHSCOPE_API_KEY`）
- 不要提交 Cookie、Token 等敏感信息
