# -*- coding: utf-8 -*-
# 这个文件是 `podcast_diarization_paraformer.py` 的逐行注释学习版。
# 目的：帮助你理解每一步的实现思路；原始可运行脚本不受影响。

import argparse  # 解析命令行参数
import json  # 读写 JSON
import os  # 读取环境变量
import re  # 正则处理文本
import sys  # 访问 stderr 和退出码
import time  # 轮询时 sleep
from collections import defaultdict  # 统计说话人指标时使用
from pathlib import Path  # 路径对象，跨平台更稳
from urllib.error import HTTPError, URLError  # 网络请求错误类型
from urllib.request import Request, urlopen  # 标准库 HTTP 请求


# 伪装成浏览器 UA，减少被远端服务拒绝请求的概率
USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/122.0.0.0 Safari/537.36"
)

# DashScope 两个可选区域端点
BASE_URLS = {
    "cn": "https://dashscope.aliyuncs.com/api/v1",
    "intl": "https://dashscope-intl.aliyuncs.com/api/v1",
}


# 自定义异常：把 urllib 的网络异常统一包装成这个类型，调用方更好处理
class ApiRequestError(RuntimeError):
    pass


def request_json(
    method: str,
    url: str,
    api_key: str,
    payload: dict | None = None,
    async_mode: bool = True,
    timeout: int = 60,
) -> dict:
    """发送 HTTP 请求并返回 JSON。

    - method: GET/POST
    - url: 接口地址
    - api_key: DashScope Key
    - payload: POST 的 JSON 体
    - async_mode: 是否加 X-DashScope-Async 头
    """
    # 构造请求头
    headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
        "User-Agent": USER_AGENT,
    }
    # 异步任务接口要求这个 header
    if async_mode:
        headers["X-DashScope-Async"] = "enable"

    # 把 payload 转成 bytes；GET 时保持 None
    data = None
    if payload is not None:
        data = json.dumps(payload).encode("utf-8")

    # 组装请求对象
    request = Request(url=url, data=data, headers=headers, method=method)

    try:
        # 发请求
        with urlopen(request, timeout=timeout) as response:
            # 接口统一按 utf-8 解码；replace 可避免偶发坏字符导致崩溃
            body = response.read().decode("utf-8", errors="replace")
            # 空响应兜底
            if not body.strip():
                return {}
            # 返回解析后的 JSON
            return json.loads(body)
    except HTTPError as exc:
        # HTTP 4xx/5xx：读出响应体帮助定位问题
        err_body = exc.read().decode("utf-8", errors="replace")
        message = f"HTTP {exc.code} {exc.reason}"
        if err_body:
            message = f"{message}: {err_body}"
        raise ApiRequestError(message) from exc
    except URLError as exc:
        # DNS/网络层错误
        raise ApiRequestError(f"URL error: {exc.reason}") from exc
    except json.JSONDecodeError as exc:
        # 返回体不是合法 JSON
        raise ApiRequestError(f"JSON decode error: {exc}") from exc


def read_json_file(path: Path) -> dict:
    """读取 JSON 文件并返回 dict。"""
    with path.open("r", encoding="utf-8") as file_obj:
        return json.load(file_obj)


def write_json_file(data: dict, path: Path) -> Path:
    """把 dict 写入 JSON 文件（UTF-8, pretty-print）。"""
    # 目标目录不存在就自动创建
    if path.parent and str(path.parent) != ".":
        path.parent.mkdir(parents=True, exist_ok=True)
    # ensure_ascii=False 保留中文，indent=2 便于阅读
    with path.open("w", encoding="utf-8") as file_obj:
        json.dump(data, file_obj, ensure_ascii=False, indent=2)
    return path.resolve()


def write_text_file(text: str, path: Path) -> Path:
    """把文本写入文件。"""
    if path.parent and str(path.parent) != ".":
        path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as file_obj:
        file_obj.write(text)
    return path.resolve()


def resolve_audio_url(audio_url: str | None, audio_info_path: str | None) -> tuple[str, str | None]:
    """解析最终要送给 ASR 的公网音频 URL。

    优先级：
    1) --audio-url 直接传入
    2) --audio-info JSON 文件里读取 audio_url
    """
    # 如果命令行直接给了音频 URL，直接使用
    if audio_url:
        return audio_url, None

    # 两个参数都没有则报错
    if not audio_info_path:
        raise ValueError("Please provide --audio-url or --audio-info")

    path = Path(audio_info_path)
    # 文件不存在直接报错
    if not path.exists():
        raise ValueError(f"audio info file does not exist: {path}")

    # 从 JSON 读取音频地址
    info = read_json_file(path)
    url = info.get("audio_url")
    if not url:
        raise ValueError(f"audio_url not found in: {path}")

    # episode_id 只是用于输出文件名前缀
    episode_id = info.get("episode_id")
    return url, episode_id


def submit_diarization_task(
    base_url: str,
    api_key: str,
    model: str,
    audio_url: str,
    language_hint: str | None,
    speaker_count: int,
) -> dict:
    """提交“录音转写 + 说话人分离”异步任务。"""
    endpoint = f"{base_url}/services/audio/asr/transcription"

    # 关键参数：打开 diarization，并告诉模型预期说话人数
    parameters = {
        "diarization_enabled": True,
        "speaker_count": speaker_count,
    }
    # 可选语言提示（如 zh）
    if language_hint:
        parameters["language_hints"] = [language_hint]

    # 注意：paraformer 这里使用 file_urls（数组）
    payload = {
        "model": model,
        "input": {
            "file_urls": [audio_url],
        },
        "parameters": parameters,
    }
    return request_json("POST", endpoint, api_key, payload=payload, async_mode=True)


def get_task_status(base_url: str, api_key: str, task_id: str) -> dict:
    """查询异步任务状态。"""
    endpoint = f"{base_url}/tasks/{task_id}"
    return request_json("GET", endpoint, api_key, payload=None, async_mode=True)


def poll_until_done(
    base_url: str,
    api_key: str,
    task_id: str,
    poll_interval: int,
    timeout_seconds: int,
) -> dict:
    """轮询直到任务结束（成功/失败/取消）或超时。"""
    started = time.time()
    while True:
        status_data = get_task_status(base_url, api_key, task_id)
        task_status = status_data.get("output", {}).get("task_status")

        # 任务终态：直接返回
        if task_status in {"SUCCEEDED", "FAILED", "CANCELED"}:
            return status_data

        # 超时保护
        if time.time() - started > timeout_seconds:
            raise TimeoutError(
                f"Polling timed out after {timeout_seconds}s for task_id={task_id}"
            )

        print(f"task_status: {task_status or 'UNKNOWN'}; wait {poll_interval}s")
        time.sleep(poll_interval)


def pick_transcription_url(task_result: dict) -> str | None:
    """从任务结果里提取转写结果下载链接 transcription_url。"""
    output = task_result.get("output", {})

    # 兼容结构1：output.result.transcription_url
    result_obj = output.get("result")
    if isinstance(result_obj, dict) and result_obj.get("transcription_url"):
        return str(result_obj["transcription_url"])

    # 兼容结构2：output.results[].transcription_url
    results = output.get("results")
    if isinstance(results, list):
        for item in results:
            if isinstance(item, dict) and item.get("transcription_url"):
                return str(item["transcription_url"])

    return None


def download_transcript_json(transcription_url: str) -> dict:
    """下载转写 JSON 文件。"""
    request = Request(transcription_url, headers={"User-Agent": USER_AGENT})
    with urlopen(request, timeout=120) as response:
        body = response.read().decode("utf-8", errors="replace")
    return json.loads(body)


def normalize_space(text: str) -> str:
    """把连续空白压缩为单空格。"""
    return re.sub(r"\s+", " ", text).strip()


def to_seconds(value) -> float | None:
    """毫秒转秒（float）；无效值返回 None。"""
    if value is None:
        return None
    try:
        return float(value) / 1000.0
    except (ValueError, TypeError):
        return None


def extract_segments(transcript_json: dict) -> list[dict]:
    """从原始 transcript 中提取句子级片段。

    输出格式示例：
    {
      "speaker_id": "0",
      "text": "...",
      "begin_time": 1234,
      "end_time": 5678,
      "begin_seconds": 1.234,
      "end_seconds": 5.678
    }
    """
    segments: list[dict] = []

    transcripts = transcript_json.get("transcripts")
    if isinstance(transcripts, list):
        for transcript in transcripts:
            if not isinstance(transcript, dict):
                continue
            sentences = transcript.get("sentences")
            if not isinstance(sentences, list):
                continue
            for sentence in sentences:
                if not isinstance(sentence, dict):
                    continue

                text = sentence.get("text")

                # 兼容 speaker 字段的多种命名
                speaker_id = sentence.get("speaker_id")
                if speaker_id is None:
                    speaker_id = sentence.get("speaker")
                if speaker_id is None:
                    speaker_id = sentence.get("spk_id")

                # 文本或 speaker 任一缺失都跳过
                if text is None or speaker_id is None:
                    continue

                normalized_text = normalize_space(str(text))
                if not normalized_text:
                    continue

                segment = {
                    "speaker_id": str(speaker_id),
                    "text": normalized_text,
                    "begin_time": sentence.get("begin_time"),
                    "end_time": sentence.get("end_time"),
                    "begin_seconds": to_seconds(sentence.get("begin_time")),
                    "end_seconds": to_seconds(sentence.get("end_time")),
                }
                segments.append(segment)

    return segments


# “访谈主持人”常见特征：问句更多
QUESTION_CUES = (
    "？",
    "?",
    "吗",
    "呢",
    "么",
    "为什么",
    "为何",
    "怎么",
    "如何",
    "是不是",
    "有没有",
    "能不能",
    "可不可以",
    "对吗",
)

# “主持开场”常见特征词
INTRO_CUES = (
    "欢迎收听",
    "欢迎来到",
    "大家好",
    "我是",
    "本期",
    "节目",
    "今天",
    "做客",
    "嘉宾",
    "我们请到",
)


def count_occurrence(text: str, tokens: tuple[str, ...]) -> int:
    """统计一组 token 在文本中的出现总次数。"""
    total = 0
    for token in tokens:
        total += text.count(token)
    return total


def guess_roles(segments: list[dict], interviewer_name: str, interviewee_name: str) -> tuple[dict, list[dict]]:
    """按启发式规则自动猜测“采访者 / 被采访者”。"""
    if not segments:
        raise ValueError("No speaker segments found in transcript")

    # 每个 speaker 的统计桶
    stats = defaultdict(lambda: {
        "turns": 0,            # 发言轮次数
        "chars": 0,            # 总字符数
        "question_score": 0,   # 问句相关分
        "intro_score": 0,      # 开场相关分
        "you_count": 0,        # “你/您”计数（采访者通常更高）
        "i_count": 0,          # “我”计数（被访者通常偏高）
    })

    # 累积统计
    for segment in segments:
        speaker_id = segment["speaker_id"]
        text = segment["text"]
        speaker_stat = stats[speaker_id]
        speaker_stat["turns"] += 1
        speaker_stat["chars"] += len(text)
        speaker_stat["question_score"] += count_occurrence(text, QUESTION_CUES)
        speaker_stat["intro_score"] += count_occurrence(text, INTRO_CUES)
        speaker_stat["you_count"] += text.count("你") + text.count("您")
        speaker_stat["i_count"] += text.count("我")

    # 计算角色分
    scored = []
    for speaker_id, speaker_stat in stats.items():
        role_score = (
            speaker_stat["question_score"] * 3.0
            + speaker_stat["intro_score"] * 4.0
            + speaker_stat["you_count"] * 0.6
            - speaker_stat["i_count"] * 0.2
            + speaker_stat["turns"] * 0.1
        )
        scored.append((speaker_id, role_score, speaker_stat))

    # 分数高者默认是采访者
    scored.sort(key=lambda item: item[1], reverse=True)
    interviewer_speaker = scored[0][0]

    # 从剩余说话人里选“字数最多”的作为被采访者
    other_speakers = [item for item in scored if item[0] != interviewer_speaker]
    if other_speakers:
        other_speakers.sort(key=lambda item: item[2]["chars"], reverse=True)
        interviewee_speaker = other_speakers[0][0]
    else:
        # 极端情况：只有一个 speaker
        interviewee_speaker = interviewer_speaker

    # 建立 speaker_id -> 人名映射
    mapping = {interviewer_speaker: interviewer_name}
    if interviewee_speaker != interviewer_speaker:
        mapping[interviewee_speaker] = interviewee_name

    # 如果出现第3人/第4人，给默认标签 Speaker1/2...
    speaker_fallback_index = 1
    for speaker_id, _, _ in scored:
        if speaker_id in mapping:
            continue
        mapping[speaker_id] = f"Speaker{speaker_fallback_index}"
        speaker_fallback_index += 1

    # 合并相邻同一说话人短间隔片段，减少碎片化
    merged_segments = []
    for segment in segments:
        name = mapping.get(segment["speaker_id"], segment["speaker_id"])
        item = {
            "speaker_id": segment["speaker_id"],
            "speaker_name": name,
            "text": segment["text"],
            "begin_time": segment.get("begin_time"),
            "end_time": segment.get("end_time"),
            "begin_seconds": segment.get("begin_seconds"),
            "end_seconds": segment.get("end_seconds"),
        }

        if merged_segments:
            prev = merged_segments[-1]
            gap = None
            if prev.get("end_seconds") is not None and item.get("begin_seconds") is not None:
                gap = item["begin_seconds"] - prev["end_seconds"]

            # 同一人且间隔 <= 2.5 秒：合并文本
            if prev["speaker_name"] == item["speaker_name"] and (gap is None or gap <= 2.5):
                prev["text"] = f"{prev['text']} {item['text']}".strip()
                prev["end_time"] = item.get("end_time")
                prev["end_seconds"] = item.get("end_seconds")
                continue

        merged_segments.append(item)

    # 生成可解释调试信息（用于 role_guess.json）
    debug_rows = []
    for speaker_id, role_score, speaker_stat in scored:
        debug_rows.append(
            {
                "speaker_id": speaker_id,
                "mapped_name": mapping.get(speaker_id),
                "role_score": round(role_score, 3),
                **speaker_stat,
            }
        )

    return {
        "interviewer_name": interviewer_name,
        "interviewee_name": interviewee_name,
        "interviewer_speaker_id": interviewer_speaker,
        "interviewee_speaker_id": interviewee_speaker,
        "speaker_mapping": mapping,
        "speaker_scores": debug_rows,
    }, merged_segments


def build_dialogue_text(segments: list[dict]) -> str:
    """导出剧本格式：`姓名：文本`。"""
    lines = []
    for item in segments:
        lines.append(f"{item['speaker_name']}：{item['text']}")
    return "\n".join(lines).strip()


def parse_args() -> argparse.Namespace:
    """命令行参数定义。"""
    parser = argparse.ArgumentParser(
        description=(
            "Run Paraformer diarization ASR and auto-guess interviewer/interviewee "
            "for podcast dialogue script output."
        )
    )
    parser.add_argument("--audio-url", help="Publicly accessible audio URL")
    parser.add_argument("--audio-info", help="Path to audio info JSON")
    parser.add_argument("--api-key", help="DashScope API key")
    parser.add_argument("--region", default="cn", choices=["cn", "intl"], help="DashScope region")
    parser.add_argument("--model", default="fun-asr", help="ASR model name")
    parser.add_argument("--language-hint", default="zh", help="Language hint")
    parser.add_argument("--speaker-count", type=int, default=2, help="Expected speaker count")
    parser.add_argument("--interviewer-name", default="鲁豫", help="Interviewer label")
    parser.add_argument("--interviewee-name", default="詹青云", help="Interviewee label")
    parser.add_argument("--poll-interval", type=int, default=5, help="Polling interval seconds")
    parser.add_argument("--timeout", type=int, default=3600, help="Polling timeout seconds")
    parser.add_argument("--output-prefix", help="Output file prefix")
    parser.add_argument("--output-dir", default=".", help="Output directory")
    return parser.parse_args()


def main() -> int:
    """主流程：提交任务 -> 轮询 -> 下载转写 -> 角色猜测 -> 导出文件。"""
    args = parse_args()

    # API Key：优先命令行，其次环境变量
    api_key = args.api_key or os.getenv("DASHSCOPE_API_KEY")
    if not api_key:
        print("Missing API key. Set DASHSCOPE_API_KEY or use --api-key", file=sys.stderr)
        return 2

    # 解析音频 URL
    try:
        audio_url, episode_id = resolve_audio_url(args.audio_url, args.audio_info)
    except ValueError as exc:
        print(str(exc), file=sys.stderr)
        return 2

    # 区域端点
    base_url = BASE_URLS[args.region]

    # 提交异步任务
    try:
        submit_result = submit_diarization_task(
            base_url=base_url,
            api_key=api_key,
            model=args.model,
            audio_url=audio_url,
            language_hint=args.language_hint,
            speaker_count=args.speaker_count,
        )
    except ApiRequestError as exc:
        print(f"Submit failed: {exc}", file=sys.stderr)
        return 2

    # 获取 task_id
    task_id = submit_result.get("output", {}).get("task_id")
    if not task_id:
        print("Submit succeeded but task_id missing", file=sys.stderr)
        print(json.dumps(submit_result, ensure_ascii=False, indent=2), file=sys.stderr)
        return 2

    print(f"task_id: {task_id}")

    # 轮询直到任务结束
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

    # 输出文件前缀：优先用户给的 prefix；否则尝试带 episode_id
    prefix_base = args.output_prefix or (f"episode_{episode_id}" if episode_id else "podcast")
    output_dir = Path(args.output_dir)

    # 保存任务状态 JSON
    task_path = output_dir / f"{prefix_base}_{task_id}_task.json"
    write_json_file(final_status, task_path)

    # 非成功任务直接返回（但 task.json 已保留）
    if task_status != "SUCCEEDED":
        print(f"Task not succeeded. Saved task status: {task_path.resolve()}", file=sys.stderr)
        return 1

    # 提取转写结果下载地址
    transcription_url = pick_transcription_url(final_status)
    if not transcription_url:
        print("Task succeeded but transcription_url missing", file=sys.stderr)
        print(f"Saved task status: {task_path.resolve()}", file=sys.stderr)
        return 1

    # 下载转写 JSON
    try:
        transcript_json = download_transcript_json(transcription_url)
    except (HTTPError, URLError, json.JSONDecodeError) as exc:
        print(f"Failed to download transcript JSON: {exc}", file=sys.stderr)
        return 2

    # 落盘原始转写
    transcript_json_path = output_dir / f"{prefix_base}_{task_id}_transcript.json"
    write_json_file(transcript_json, transcript_json_path)

    # 抽取 speaker 分段
    segments = extract_segments(transcript_json)
    if not segments:
        print("No speaker diarization segments found in transcript.", file=sys.stderr)
        print(f"transcript_json: {transcript_json_path.resolve()}", file=sys.stderr)
        return 1

    # 自动角色猜测 + 命名后的分段
    role_info, named_segments = guess_roles(
        segments=segments,
        interviewer_name=args.interviewer_name,
        interviewee_name=args.interviewee_name,
    )

    # 导出剧本 TXT
    dialogue_text = build_dialogue_text(named_segments)
    dialogue_path = output_dir / f"{prefix_base}_{task_id}_dialogue.txt"
    write_text_file(dialogue_text, dialogue_path)

    # 导出角色猜测明细 JSON
    role_path = output_dir / f"{prefix_base}_{task_id}_role_guess.json"
    role_payload = {
        "task_id": task_id,
        "audio_url": audio_url,
        "transcription_url": transcription_url,
        **role_info,
    }
    write_json_file(role_payload, role_path)

    # 控制台打印最终结果路径
    print(f"audio_url          : {audio_url}")
    print(f"task_status_json   : {task_path.resolve()}")
    print(f"transcript_json    : {transcript_json_path.resolve()}")
    print(f"role_guess_json    : {role_path.resolve()}")
    print(f"dialogue_txt       : {dialogue_path.resolve()}")
    print(f"interviewer_id     : {role_info['interviewer_speaker_id']} -> {args.interviewer_name}")
    print(f"interviewee_id     : {role_info['interviewee_speaker_id']} -> {args.interviewee_name}")

    return 0


# 脚本入口
if __name__ == "__main__":
    raise SystemExit(main())
