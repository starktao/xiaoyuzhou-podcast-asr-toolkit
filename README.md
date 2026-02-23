# Xiaoyuzhou Podcast ASR Toolkit

Toolkit for extracting Xiaoyuzhou podcast audio, running ASR + diarization, and reviewing speaker labels.

## What this repo contains

- `podcast_diarization_paraformer.py`
  - Main pipeline for long-form podcast transcription with speaker diarization.
  - Default model: `fun-asr`.
  - Auto-guesses interviewer/interviewee from dialogue patterns.
  - Outputs task status, transcript JSON, role-guess JSON, and dialogue text.

- `podcast_diarization_paraformer_commented.py`
  - Fully commented learning version of the main pipeline.

- `xiaoyuzhou_audio_info.py`
  - Extracts episode metadata and public `audio_url` from Xiaoyuzhou episode page.
  - Optional audio download.

- `qwen_asr_filetrans.py`
  - ASR-only path using Qwen filetrans model.

- `qwen_dialogue_reviewer.py`
  - Optional Qwen text-model review for speaker-label mistakes.
  - Outputs suggestions only; does not modify source dialogue file.

- `frontend-vue`
  - Vue frontend with QkNote style.
  - Supports URL input, API key validation, on-page dialogue display, and one-click copy.

## Requirements

- Python 3.10+
- Node.js 18+ (for frontend)
- DashScope API key
- Network access to Xiaoyuzhou media URL and DashScope API

## One-click startup on Windows

Use the root script:

```bat
start_windows.bat
```

What it does:

- Checks `Python`/`Node.js`/`npm`
- Creates `.venv` automatically (first run)
- Installs backend deps from `backend/requirements.txt`
- Installs frontend deps from `frontend-vue/package.json`
- Starts backend on `http://127.0.0.1:8000`
- Starts frontend on `http://127.0.0.1:5173`
- Opens browser automatically

To stop, close the two terminal windows named `Xiaoyuzhou Backend` and `Xiaoyuzhou Frontend`.

## Backend API Service (for frontend)

This project now includes a FastAPI backend in `backend/main.py` that directly reuses
the logic from `podcast_diarization_paraformer.py` and defaults to the recommended model `fun-asr`.

Install backend dependencies:

```bash
pip install -r backend/requirements.txt
```

Set API key (optional if frontend sends `api_key`):

```bash
# PowerShell
$env:DASHSCOPE_API_KEY="your_key_here"
```

Run backend server:

```bash
uvicorn backend.main:app --host 0.0.0.0 --port 8000 --reload
```

Main API endpoint:

- `POST /api/podcast/process`
- `GET /api/health`
- `POST /api/auth/validate-key`

## CLI Scripts Quick Start

### 1) Extract audio URL

```bash
python xiaoyuzhou_audio_info.py "https://www.xiaoyuzhoufm.com/episode/<episode_id>?s=<token>" --json
```

### 2) Run diarization pipeline

```bash
python podcast_diarization_paraformer.py \
  --audio-info "audio_info_<episode_id>.json" \
  --interviewer-name "Interviewer" \
  --interviewee-name "Interviewee"
```

Outputs:

- `*_task.json`
- `*_transcript.json`
- `*_role_guess.json`
- `*_dialogue.txt`

### 3) Optional review pass

```bash
python qwen_dialogue_reviewer.py \
  --dialogue-file "<your_dialogue_file>.txt" \
  --model qwen-plus
```

### 4) Optional ASR-only path

```bash
python qwen_asr_filetrans.py --audio-info "audio_info_<episode_id>.json"
```

## Model Recommendation

For `podcast_diarization_paraformer.py`, two models were tested:

- `paraformer-v2` (first tested)
- `fun-asr` (second tested)

In tested podcast cases, **`fun-asr` performed better overall** (especially speaker split consistency and transcript readability).  
The script therefore defaults to `fun-asr`.

Compare models manually:

```bash
python podcast_diarization_paraformer.py --audio-info "audio_info_<episode_id>.json" --model paraformer-v2
python podcast_diarization_paraformer.py --audio-info "audio_info_<episode_id>.json" --model fun-asr
```

## Frontend (Vue)

### Run

```bash
cd frontend-vue
npm install
npm run dev
```

Run backend (`uvicorn backend.main:app --host 0.0.0.0 --port 8000 --reload`) before using frontend submit.

### Frontend features

- Input Xiaoyuzhou episode URL
- Input DashScope API key in page
- Click "确认密钥" to validate API key first
- Submit to backend API
- Show transcript/dialogue result in page
- Copy dialogue content

### API expected by frontend

- `POST /api/podcast/process`
- `POST /api/auth/validate-key`

Request body:

```json
{
  "episode_url": "https://www.xiaoyuzhoufm.com/episode/...",
  "api_key": "sk-..."
}
```

Accepted response fields (any compatible subset):

- `episode_id`
- `episode_title`
- `audio_url`
- `task_id`
- `task_status`
- `transcript_text`
- `dialogue_text`
- `role_guess`

## Security note

- Keep API keys out of source files.
- Prefer environment variables like `DASHSCOPE_API_KEY`.
- Never commit cookies or personal access tokens.
