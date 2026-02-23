import argparse
import json
import os
import sys
import time
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen


USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/122.0.0.0 Safari/537.36"
)

BASE_URLS = {
    "cn": "https://dashscope.aliyuncs.com/api/v1",
    "intl": "https://dashscope-intl.aliyuncs.com/api/v1",
}


class ApiRequestError(RuntimeError):
    pass


def read_json_file(path: Path) -> dict:
    with path.open("r", encoding="utf-8") as file_obj:
        return json.load(file_obj)


def write_json_file(data: dict, path: Path) -> Path:
    if path.parent and str(path.parent) != ".":
        path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as file_obj:
        json.dump(data, file_obj, ensure_ascii=False, indent=2)
    return path.resolve()


def write_text_file(text: str, path: Path) -> Path:
    if path.parent and str(path.parent) != ".":
        path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as file_obj:
        file_obj.write(text)
    return path.resolve()


def request_json(
    method: str,
    url: str,
    api_key: str,
    payload: dict | None = None,
    async_mode: bool = True,
    timeout: int = 60,
) -> dict:
    headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
        "User-Agent": USER_AGENT,
    }
    if async_mode:
        headers["X-DashScope-Async"] = "enable"

    data = None
    if payload is not None:
        data = json.dumps(payload).encode("utf-8")

    request = Request(url=url, data=data, headers=headers, method=method)

    try:
        with urlopen(request, timeout=timeout) as response:
            response_text = response.read().decode("utf-8", errors="replace")
            if not response_text.strip():
                return {}
            return json.loads(response_text)
    except HTTPError as exc:
        body = exc.read().decode("utf-8", errors="replace")
        message = f"HTTP {exc.code} {exc.reason}"
        if body:
            message = f"{message}: {body}"
        raise ApiRequestError(message) from exc
    except URLError as exc:
        raise ApiRequestError(f"URL error: {exc.reason}") from exc
    except json.JSONDecodeError as exc:
        raise ApiRequestError(f"JSON decode error: {exc}") from exc


def resolve_audio_url(audio_url: str | None, audio_info_path: str | None) -> tuple[str, str | None]:
    if audio_url:
        return audio_url, None

    if not audio_info_path:
        raise ValueError("Please provide --audio-url or --audio-info")

    path = Path(audio_info_path)
    if not path.exists():
        raise ValueError(f"audio info file does not exist: {path}")

    info = read_json_file(path)
    url = info.get("audio_url")
    if not url:
        raise ValueError(f"audio_url not found in: {path}")

    episode_id = info.get("episode_id")
    return url, episode_id


def submit_transcription_task(
    base_url: str,
    api_key: str,
    model: str,
    audio_url: str,
    language: str | None,
    context_text: str | None,
    enable_itn: bool,
    enable_words: bool,
) -> dict:
    endpoint = f"{base_url}/services/audio/asr/transcription"
    parameters = {
        "enable_itn": enable_itn,
        "enable_words": enable_words,
    }
    if language:
        parameters["language"] = language
    if context_text:
        parameters["text"] = context_text

    payload = {
        "model": model,
        "input": {
            "file_url": audio_url,
        },
        "parameters": parameters,
    }
    return request_json("POST", endpoint, api_key, payload=payload, async_mode=True)


def get_task_status(base_url: str, api_key: str, task_id: str) -> dict:
    endpoint = f"{base_url}/tasks/{task_id}"
    return request_json("GET", endpoint, api_key, payload=None, async_mode=True)


def poll_until_done(
    base_url: str,
    api_key: str,
    task_id: str,
    poll_interval: int,
    timeout_seconds: int,
) -> dict:
    started = time.time()
    while True:
        status_data = get_task_status(base_url, api_key, task_id)
        task_status = status_data.get("output", {}).get("task_status")

        if task_status in {"SUCCEEDED", "FAILED", "CANCELED"}:
            return status_data

        if time.time() - started > timeout_seconds:
            raise TimeoutError(
                f"Polling timed out after {timeout_seconds}s for task_id={task_id}"
            )

        print(f"task_status: {task_status or 'UNKNOWN'}; wait {poll_interval}s")
        time.sleep(poll_interval)


def download_json_from_url(url: str, timeout: int = 60) -> dict:
    request = Request(url, headers={"User-Agent": USER_AGENT})
    with urlopen(request, timeout=timeout) as response:
        body = response.read().decode("utf-8", errors="replace")
    return json.loads(body)


def extract_full_text(transcript_json: dict) -> str:
    texts = []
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


def pick_transcription_url(task_result: dict) -> str | None:
    output = task_result.get("output", {})

    result_obj = output.get("result")
    if isinstance(result_obj, dict) and result_obj.get("transcription_url"):
        return str(result_obj["transcription_url"])

    results = output.get("results")
    if not isinstance(results, list):
        return None
    for item in results:
        if isinstance(item, dict) and item.get("transcription_url"):
            return str(item["transcription_url"])
    return None


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Submit Xiaoyuzhou audio URL to Qwen filetrans ASR and save text output."
    )
    parser.add_argument(
        "--audio-url",
        help="Publicly accessible audio URL",
    )
    parser.add_argument(
        "--audio-info",
        help="Path to audio info JSON (e.g. audio_info_xxx.json)",
    )
    parser.add_argument(
        "--api-key",
        help="DashScope API key (recommended: use env DASHSCOPE_API_KEY)",
    )
    parser.add_argument(
        "--region",
        default="cn",
        choices=["cn", "intl"],
        help="DashScope endpoint region",
    )
    parser.add_argument(
        "--model",
        default="qwen3-asr-flash-filetrans",
        help="ASR model name",
    )
    parser.add_argument(
        "--language",
        default="zh",
        help="Language code (e.g. zh, en)",
    )
    parser.add_argument(
        "--context-text",
        help="Context text for customized ASR (podcast background, names, terms)",
    )
    parser.add_argument(
        "--context-file",
        help="Read context text from file (UTF-8)",
    )
    parser.add_argument(
        "--enable-itn",
        action="store_true",
        help="Enable inverse text normalization",
    )
    parser.add_argument(
        "--enable-words",
        action="store_true",
        help="Enable word-level timestamps in result",
    )
    parser.add_argument(
        "--poll-interval",
        type=int,
        default=5,
        help="Polling interval seconds",
    )
    parser.add_argument(
        "--timeout",
        type=int,
        default=3600,
        help="Polling timeout seconds",
    )
    parser.add_argument(
        "--output-prefix",
        help="Output filename prefix",
    )
    parser.add_argument(
        "--output-dir",
        default=".",
        help="Output directory",
    )
    return parser.parse_args()


def main() -> int:
    args = parse_args()

    api_key = args.api_key or os.getenv("DASHSCOPE_API_KEY")
    if not api_key:
        print("Missing API key. Set DASHSCOPE_API_KEY or use --api-key", file=sys.stderr)
        return 2

    try:
        audio_url, episode_id = resolve_audio_url(args.audio_url, args.audio_info)
    except ValueError as exc:
        print(str(exc), file=sys.stderr)
        return 2

    context_text = args.context_text
    if args.context_file:
        try:
            context_text = Path(args.context_file).read_text(encoding="utf-8").strip()
        except OSError as exc:
            print(f"Failed to read context file: {exc}", file=sys.stderr)
            return 2

    base_url = BASE_URLS[args.region]

    try:
        submit_result = submit_transcription_task(
            base_url=base_url,
            api_key=api_key,
            model=args.model,
            audio_url=audio_url,
            language=args.language,
            context_text=context_text,
            enable_itn=args.enable_itn,
            enable_words=args.enable_words,
        )
    except ApiRequestError as exc:
        print(f"Submit failed: {exc}", file=sys.stderr)
        return 2

    task_id = submit_result.get("output", {}).get("task_id")
    if not task_id:
        print("Submit succeeded but task_id missing", file=sys.stderr)
        print(json.dumps(submit_result, ensure_ascii=False, indent=2), file=sys.stderr)
        return 2

    print(f"task_id: {task_id}")

    try:
        final_status = poll_until_done(
            base_url=base_url,
            api_key=api_key,
            task_id=task_id,
            poll_interval=args.poll_interval,
            timeout_seconds=args.timeout,
        )
    except (ApiRequestError, TimeoutError) as exc:
        print(f"Polling failed: {exc}", file=sys.stderr)
        return 2

    task_status = final_status.get("output", {}).get("task_status")
    print(f"final_task_status: {task_status}")

    prefix_base = args.output_prefix or (f"episode_{episode_id}" if episode_id else "qwen_asr")
    output_dir = Path(args.output_dir)

    task_path = output_dir / f"{prefix_base}_{task_id}_task.json"
    write_json_file(final_status, task_path)

    if task_status != "SUCCEEDED":
        print(f"Task not succeeded. Saved task status: {task_path.resolve()}", file=sys.stderr)
        return 1

    transcription_url = pick_transcription_url(final_status)
    if not transcription_url:
        print("Task succeeded but transcription_url missing", file=sys.stderr)
        print(f"Saved task status: {task_path.resolve()}", file=sys.stderr)
        return 1

    try:
        transcript_json = download_json_from_url(transcription_url)
    except (HTTPError, URLError, json.JSONDecodeError) as exc:
        print(f"Failed to download transcript JSON: {exc}", file=sys.stderr)
        return 2

    transcript_json_path = output_dir / f"{prefix_base}_{task_id}_transcript.json"
    write_json_file(transcript_json, transcript_json_path)

    transcript_text = extract_full_text(transcript_json)
    text_path = output_dir / f"{prefix_base}_{task_id}.txt"
    write_text_file(transcript_text, text_path)

    print(f"audio_url             : {audio_url}")
    print(f"task_status_json      : {task_path.resolve()}")
    print(f"transcript_json       : {transcript_json_path.resolve()}")
    print(f"transcript_text       : {text_path.resolve()}")
    print(f"transcription_url     : {transcription_url}")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
