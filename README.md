# Xiaoyuzhou Podcast ASR Toolkit

Python scripts for extracting audio from a Xiaoyuzhou episode page, running ASR, diarization, and optional post-review of speaker labels.

## What this repo contains

- `podcast_diarization_paraformer.py`
  - Main pipeline for long-form podcast transcription with speaker diarization.
  - Uses DashScope ASR (`fun-asr` by default).
  - Auto-guesses interviewer/interviewee from conversation patterns.
  - Exports task status, raw transcript JSON, role mapping JSON, and dialogue text.

- `podcast_diarization_paraformer_commented.py`
  - Fully commented learning version of the same pipeline.
  - Useful for understanding implementation details line by line.

- `xiaoyuzhou_audio_info.py`
  - Extracts episode metadata and public `audio_url` from Xiaoyuzhou episode pages.
  - Optionally downloads the audio file locally.

- `qwen_asr_filetrans.py`
  - Alternative ASR-only path using Qwen filetrans model.
  - Best when you only need transcript text (no diarization/role assignment).

- `qwen_dialogue_reviewer.py`
  - Optional post-check layer using Qwen text model.
  - Reviews a dialogue file and reports likely speaker-label mistakes.
  - Does **not** modify original files.

## Requirements

- Python 3.10+
- A DashScope API key
- Internet access to Xiaoyuzhou media links and DashScope API endpoints

## Setup

```bash
pip install -U pip
```

Set API key (recommended):

```bash
# PowerShell
$env:DASHSCOPE_API_KEY="your_key_here"
```

## Quick Start

### 1) Extract audio URL from episode page

```bash
python xiaoyuzhou_audio_info.py "https://www.xiaoyuzhoufm.com/episode/<episode_id>?s=<token>" --json
```

This saves an `audio_info_<episode_id>.json` file by default.

### 2) Run diarization + role guessing (main path)

```bash
python podcast_diarization_paraformer.py \
  --audio-info "audio_info_<episode_id>.json" \
  --interviewer-name "鲁豫" \
  --interviewee-name "詹青云"
```

Main outputs:

- `*_task.json`
- `*_transcript.json`
- `*_role_guess.json`
- `*_dialogue.txt`

## Model Recommendation

For the diarization pipeline (`podcast_diarization_paraformer.py`), we tested two ASR models:

- `paraformer-v2` (first tested)
- `fun-asr` (second tested)

Based on our experiments, **`fun-asr` performs better overall**, especially on speaker split consistency and transcript readability.
This is why the script currently uses `fun-asr` as the default model.

If you want to compare both models on your own audio, run:

```bash
python podcast_diarization_paraformer.py --audio-info "audio_info_<episode_id>.json" --model paraformer-v2
python podcast_diarization_paraformer.py --audio-info "audio_info_<episode_id>.json" --model fun-asr
```

### 3) (Optional) Review speaker-label errors with Qwen text model

```bash
python qwen_dialogue_reviewer.py \
  --dialogue-file "<your_dialogue_file>.txt" \
  --model qwen-plus
```

This generates:

- `*_qwen_review.json`
- `*_qwen_review.txt`

### 4) (Optional) ASR-only path with Qwen filetrans

```bash
python qwen_asr_filetrans.py --audio-info "audio_info_<episode_id>.json"
```

## Notes

- Xiaoyuzhou page responses may expose audio metadata but not full subtitle text.
- Diarization labels from ASR are usually generic (for example `speaker0`, `speaker1`); human names are inferred by heuristic rules.
- Keep API keys out of source files. Use environment variables.

## License

No license file is included yet. Add one before public distribution if needed.
