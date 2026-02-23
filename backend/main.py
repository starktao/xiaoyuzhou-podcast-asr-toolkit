import os
import sys
from pathlib import Path
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from fastapi import FastAPI, HTTPException
from fastapi.concurrency import run_in_threadpool
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field


PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

import podcast_diarization_paraformer as diarization  # noqa: E402
import xiaoyuzhou_audio_info as xiaoyuzhou  # noqa: E402


DEFAULT_MODEL = "fun-asr"


class ProcessRequest(BaseModel):
    episode_url: str = Field(..., description="Xiaoyuzhou episode URL")
    region: str = Field(default="cn", description="DashScope region: cn or intl")
    model: str = Field(default=DEFAULT_MODEL, description="ASR model name")
    language_hint: str = Field(default="zh", description="Language hint")
    speaker_count: int = Field(default=2, ge=1, le=20)
    interviewer_name: str = Field(default="鲁豫")
    interviewee_name: str = Field(default="詹青云")
    poll_interval: int = Field(default=5, ge=1, le=60)
    timeout: int = Field(default=3600, ge=30, le=21600)
    output_dir: str = Field(default="backend_outputs")
    save_files: bool = Field(default=True)
    api_key: str | None = Field(default=None, description="Optional DashScope API key override")


class ValidateApiKeyRequest(BaseModel):
    api_key: str = Field(..., description="DashScope API key")
    region: str = Field(default="auto", description="DashScope region: cn / intl / auto")


def _extract_transcript_text(transcript_json: dict) -> str:
    texts: list[str] = []
    transcripts = transcript_json.get("transcripts")
    if isinstance(transcripts, list):
        for item in transcripts:
            if isinstance(item, dict):
                text = item.get("text")
                if text:
                    texts.append(str(text).strip())
    if texts:
        return "\n\n".join(texts).strip()

    sentences = transcript_json.get("sentences")
    if isinstance(sentences, list):
        for item in sentences:
            if isinstance(item, dict):
                text = item.get("text")
                if text:
                    texts.append(str(text).strip())
    return "\n".join(texts).strip()


def _persist_outputs(
    *,
    save_files: bool,
    output_dir: str,
    prefix_base: str,
    task_id: str,
    audio_info: dict,
    final_status: dict,
    transcript_json: dict,
    role_payload: dict,
    dialogue_text: str,
) -> dict[str, str]:
    if not save_files:
        return {}

    out_dir = Path(output_dir)
    files: dict[str, str] = {}

    audio_info_path = out_dir / f"{prefix_base}_{task_id}_audio_info.json"
    task_path = out_dir / f"{prefix_base}_{task_id}_task.json"
    transcript_path = out_dir / f"{prefix_base}_{task_id}_transcript.json"
    role_path = out_dir / f"{prefix_base}_{task_id}_role_guess.json"
    dialogue_path = out_dir / f"{prefix_base}_{task_id}_dialogue.txt"

    diarization.write_json_file(audio_info, audio_info_path)
    diarization.write_json_file(final_status, task_path)
    diarization.write_json_file(transcript_json, transcript_path)
    diarization.write_json_file(role_payload, role_path)
    diarization.write_text_file(dialogue_text, dialogue_path)

    files["audio_info_json"] = str(audio_info_path.resolve())
    files["task_json"] = str(task_path.resolve())
    files["transcript_json"] = str(transcript_path.resolve())
    files["role_guess_json"] = str(role_path.resolve())
    files["dialogue_txt"] = str(dialogue_path.resolve())
    return files


def _validate_api_key_once(api_key: str, region: str) -> tuple[bool, str]:
    token = (api_key or "").strip()
    if not token:
        raise ValueError("api_key is required.")

    base_url = diarization.BASE_URLS.get(region)
    if not base_url:
        raise ValueError("Invalid region. Use 'cn' or 'intl'.")

    endpoint = f"{base_url}/tasks/ping-auth-check"
    request = Request(
        endpoint,
        headers={
            "Authorization": f"Bearer {token}",
            "User-Agent": diarization.USER_AGENT,
        },
        method="GET",
    )

    try:
        with urlopen(request, timeout=20):
            return True, "API 密钥校验通过。"
    except HTTPError as exc:
        body = exc.read().decode("utf-8", errors="replace")
        if exc.code in {401, 403}:
            return False, "API 密钥错误，请重新填写。"
        if exc.code in {400, 404, 405}:
            return True, "API 密钥校验通过。"
        if "InvalidAccessKeyId" in body or "Unauthorized" in body:
            return False, "API 密钥错误，请重新填写。"
        if 500 <= exc.code < 600:
            return False, f"DashScope 服务暂时不可用（HTTP {exc.code}），请稍后重试。"
        return False, f"密钥校验失败（HTTP {exc.code}）。"
    except (URLError, TimeoutError, OSError) as exc:
        return False, f"无法连接 DashScope：{exc}"
    except Exception as exc:  # noqa: BLE001
        return False, f"密钥校验过程异常：{exc}"


def validate_api_key_sync(api_key: str, region: str) -> tuple[bool, str, str | None]:
    token = (api_key or "").strip()
    if not token:
        raise ValueError("api_key is required.")

    requested = (region or "auto").strip().lower()
    if requested not in {"auto", "cn", "intl"}:
        raise ValueError("Invalid region. Use 'cn', 'intl', or 'auto'.")

    if requested in {"cn", "intl"}:
        valid, message = _validate_api_key_once(token, requested)
        if valid:
            return True, f"{message}（region={requested}）", requested
        return False, message, None

    failed_messages: dict[str, str] = {}
    for candidate in ("cn", "intl"):
        valid, message = _validate_api_key_once(token, candidate)
        if valid:
            return True, f"{message}（region={candidate}）", candidate
        failed_messages[candidate] = message

    cn_msg = failed_messages.get("cn", "未知错误")
    intl_msg = failed_messages.get("intl", "未知错误")
    return False, f"cn: {cn_msg} | intl: {intl_msg}", None


def process_episode_sync(request: ProcessRequest) -> dict[str, Any]:
    api_key = request.api_key or os.getenv("DASHSCOPE_API_KEY")
    if not api_key:
        raise ValueError("Missing API key. Set DASHSCOPE_API_KEY or provide api_key in request.")

    base_url = diarization.BASE_URLS.get(request.region)
    if not base_url:
        raise ValueError("Invalid region. Use 'cn' or 'intl'.")

    try:
        html_text = xiaoyuzhou.fetch_html(request.episode_url)
    except HTTPError as exc:
        raise RuntimeError(f"Failed to load episode page: HTTP {exc.code} {exc.reason}") from exc
    except URLError as exc:
        raise RuntimeError(f"Failed to load episode page: {exc.reason}") from exc

    audio_info = xiaoyuzhou.extract_audio_info(request.episode_url, html_text)
    audio_url = audio_info.get("audio_url")
    episode_id = audio_info.get("episode_id")
    episode_title = audio_info.get("episode_title")

    if not audio_url:
        raise RuntimeError("audio_url not found on episode page. The page may require login or format changed.")

    submit_result = diarization.submit_diarization_task(
        base_url=base_url,
        api_key=api_key,
        model=request.model,
        audio_url=audio_url,
        language_hint=request.language_hint,
        speaker_count=request.speaker_count,
    )

    task_id = submit_result.get("output", {}).get("task_id")
    if not task_id:
        raise RuntimeError("Submit succeeded but task_id is missing.")

    final_status = diarization.poll_until_done(
        base_url=base_url,
        api_key=api_key,
        task_id=task_id,
        poll_interval=request.poll_interval,
        timeout_seconds=request.timeout,
    )
    task_status = final_status.get("output", {}).get("task_status")
    if task_status != "SUCCEEDED":
        raise RuntimeError(f"ASR task status is {task_status}, not SUCCEEDED.")

    transcription_url = diarization.pick_transcription_url(final_status)
    if not transcription_url:
        raise RuntimeError("Task succeeded but transcription_url is missing.")

    transcript_json = diarization.download_transcript_json(transcription_url)
    segments = diarization.extract_segments(transcript_json)
    if not segments:
        raise RuntimeError("No diarization speaker segments found in transcript result.")

    role_info, named_segments = diarization.guess_roles(
        segments=segments,
        interviewer_name=request.interviewer_name,
        interviewee_name=request.interviewee_name,
    )
    dialogue_text = diarization.build_dialogue_text(named_segments)
    transcript_text = _extract_transcript_text(transcript_json)

    role_payload = {
        "task_id": task_id,
        "audio_url": audio_url,
        "transcription_url": transcription_url,
        **role_info,
    }

    prefix_base = f"episode_{episode_id}" if episode_id else "podcast"
    files = _persist_outputs(
        save_files=request.save_files,
        output_dir=request.output_dir,
        prefix_base=prefix_base,
        task_id=task_id,
        audio_info=audio_info,
        final_status=final_status,
        transcript_json=transcript_json,
        role_payload=role_payload,
        dialogue_text=dialogue_text,
    )

    return {
        "episode_id": episode_id,
        "episode_title": episode_title,
        "audio_url": audio_url,
        "task_id": task_id,
        "task_status": task_status,
        "model": request.model,
        "region": request.region,
        "transcription_url": transcription_url,
        "transcript_text": transcript_text,
        "dialogue_text": dialogue_text,
        "role_guess": role_info,
        "audio_info": audio_info,
        "files": files,
    }


app = FastAPI(title="Xiaoyuzhou Podcast ASR Backend", version="0.1.0")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.get("/api/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


@app.post("/api/auth/validate-key")
async def validate_api_key(request: ValidateApiKeyRequest) -> dict[str, Any]:
    try:
        valid, message, detected_region = await run_in_threadpool(
            validate_api_key_sync,
            request.api_key,
            request.region,
        )
        return {
            "ok": valid,
            "valid": valid,
            "message": message,
            "region": detected_region,
        }
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:  # noqa: BLE001
        return {
            "ok": False,
            "valid": False,
            "message": f"密钥校验过程异常：{exc}",
        }


@app.post("/api/podcast/process")
async def process_podcast(request: ProcessRequest) -> dict[str, Any]:
    try:
        result = await run_in_threadpool(process_episode_sync, request)
        return {"ok": True, "result": result}
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except diarization.ApiRequestError as exc:
        raise HTTPException(status_code=502, detail=f"DashScope request failed: {exc}") from exc
    except TimeoutError as exc:
        raise HTTPException(status_code=504, detail=f"Polling timeout: {exc}") from exc
    except (HTTPError, URLError) as exc:
        raise HTTPException(status_code=502, detail=f"Network error: {exc}") from exc
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=500, detail=str(exc)) from exc
