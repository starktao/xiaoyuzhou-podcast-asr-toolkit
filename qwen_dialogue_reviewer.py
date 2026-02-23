import argparse
import json
import os
import re
import sys
from datetime import datetime, timezone
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen


DEFAULT_BASE_URL = "https://dashscope.aliyuncs.com/compatible-mode/v1"
DEFAULT_MODEL = "qwen-plus"

DEFAULT_BACKGROUND = (
    "这是播客访谈文本，采访者是鲁豫，被采访者是詹青云。"
    "大多数行本身是正确的。请只找明显说话人归属错误，"
    "并保持非常保守，不确定就不要报。"
)


def read_text(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def write_text(path: Path, content: str) -> Path:
    if path.parent and str(path.parent) != ".":
        path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")
    return path.resolve()


def write_json(path: Path, data: dict) -> Path:
    if path.parent and str(path.parent) != ".":
        path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    return path.resolve()


def parse_dialogue_lines(path: Path) -> list[dict]:
    raw_lines = read_text(path).splitlines()
    entries: list[dict] = []

    for idx, raw_line in enumerate(raw_lines, start=1):
        line = raw_line.strip()
        if not line:
            continue
        if "：" not in line:
            continue

        speaker, text = line.split("：", 1)
        speaker = speaker.strip()
        text = text.strip()
        if not speaker or not text:
            continue

        entries.append(
            {
                "line_number": idx,
                "speaker": speaker,
                "text": text,
                "line": line,
            }
        )

    return entries


def chunk_entries(entries: list[dict], chunk_size: int, overlap: int) -> list[list[dict]]:
    if chunk_size <= 0:
        raise ValueError("chunk_size must be > 0")
    if overlap < 0:
        raise ValueError("overlap must be >= 0")
    if overlap >= chunk_size:
        raise ValueError("overlap must be < chunk_size")

    chunks: list[list[dict]] = []
    step = chunk_size - overlap
    start = 0
    while start < len(entries):
        end = min(start + chunk_size, len(entries))
        chunks.append(entries[start:end])
        if end == len(entries):
            break
        start += step
    return chunks


def build_messages(
    background: str,
    entries_chunk: list[dict],
    max_issues_per_chunk: int,
) -> list[dict]:
    schema_text = {
        "issues": [
            {
                "line_number": 123,
                "original_line": "鲁豫：也还凑合。",
                "suggested_line": "詹青云：也还凑合。",
                "reason": "前后语义延续同一说话人，明显是被采访者续接。",
                "confidence": 0.92,
            }
        ]
    }

    system_prompt = (
        "你是播客分角色质检员。\n"
        "任务：仅识别‘明显’的说话人标注错误。\n"
        "规则：\n"
        "1) 大部分行是正确的，严格避免过度修改。\n"
        "2) 只有在上下文语义/语气/话轮承接非常明显时才报错。\n"
        "3) 仅建议修改说话人，不重写正文内容。\n"
        "4) 不确定就不要报错。\n"
        "5) 只输出 JSON 对象，且字段为 issues。"
    )

    user_prompt = (
        f"背景信息：\n{background}\n\n"
        "输出 JSON 格式示例：\n"
        f"{json.dumps(schema_text, ensure_ascii=False, indent=2)}\n\n"
        "输入对话行（JSON 数组）：\n"
        f"{json.dumps(entries_chunk, ensure_ascii=False, indent=2)}\n\n"
        "请返回一个 JSON 对象：\n"
        f"- 最多返回 {max_issues_per_chunk} 条 issue；\n"
        "- 若没有明显问题，返回 {\"issues\": []}。"
    )

    return [
        {"role": "system", "content": system_prompt},
        {"role": "user", "content": user_prompt},
    ]


def call_qwen_chat(
    api_key: str,
    base_url: str,
    model: str,
    messages: list[dict],
    temperature: float,
    timeout: int,
) -> str:
    endpoint = base_url.rstrip("/") + "/chat/completions"
    payload = {
        "model": model,
        "messages": messages,
        "temperature": temperature,
        "response_format": {"type": "json_object"},
    }

    request = Request(
        endpoint,
        data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        headers={
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
        },
        method="POST",
    )

    try:
        with urlopen(request, timeout=timeout) as response:
            body = response.read().decode("utf-8", errors="replace")
    except HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace")
        raise RuntimeError(f"HTTP {exc.code} {exc.reason}: {detail}") from exc
    except URLError as exc:
        raise RuntimeError(f"URL error: {exc.reason}") from exc

    try:
        data = json.loads(body)
    except json.JSONDecodeError as exc:
        raise RuntimeError(f"Invalid JSON response: {exc}\nRaw: {body[:500]}") from exc

    choices = data.get("choices")
    if not isinstance(choices, list) or not choices:
        raise RuntimeError(f"No choices in response: {body[:1000]}")

    message = choices[0].get("message", {})
    content = message.get("content")
    if not isinstance(content, str):
        raise RuntimeError(f"Missing text content in response: {body[:1000]}")

    return content


def extract_json_object(text: str) -> dict:
    text = text.strip()

    try:
        return json.loads(text)
    except json.JSONDecodeError:
        pass

    match = re.search(r"\{[\s\S]*\}", text)
    if match:
        try:
            return json.loads(match.group(0))
        except json.JSONDecodeError:
            pass

    raise ValueError(f"Cannot parse JSON object from model output: {text[:500]}")


def parse_confidence(value) -> float:
    try:
        confidence = float(value)
    except (TypeError, ValueError):
        return 0.0
    if confidence < 0:
        return 0.0
    if confidence > 1:
        return 1.0
    return confidence


def normalize_issues(
    issues: list,
    allowed_line_numbers: set[int],
) -> list[dict]:
    normalized: list[dict] = []

    if not isinstance(issues, list):
        return normalized

    for issue in issues:
        if not isinstance(issue, dict):
            continue

        line_number = issue.get("line_number")
        try:
            line_number_int = int(line_number)
        except (TypeError, ValueError):
            continue
        if line_number_int not in allowed_line_numbers:
            continue

        original_line = issue.get("original_line")
        suggested_line = issue.get("suggested_line")
        reason = issue.get("reason")
        confidence = parse_confidence(issue.get("confidence", 0.0))

        if not isinstance(original_line, str) or not original_line.strip():
            continue
        if not isinstance(suggested_line, str) or not suggested_line.strip():
            continue
        if not isinstance(reason, str):
            reason = ""

        normalized.append(
            {
                "line_number": line_number_int,
                "original_line": original_line.strip(),
                "suggested_line": suggested_line.strip(),
                "reason": reason.strip(),
                "confidence": confidence,
            }
        )

    return normalized


def dedupe_issues(issues: list[dict]) -> list[dict]:
    best: dict[int, dict] = {}
    for issue in issues:
        line_number = issue["line_number"]
        old = best.get(line_number)
        if old is None or issue.get("confidence", 0.0) > old.get("confidence", 0.0):
            best[line_number] = issue
    return [best[key] for key in sorted(best.keys())]


def build_text_report(issues: list[dict]) -> str:
    if not issues:
        return "未发现明显说话人归属错误。\n"

    lines = []
    for issue in issues:
        lines.append(f"第 {issue['line_number']} 行可能有问题")
        lines.append(f"原文：{issue['original_line']}")
        lines.append(f"建议：{issue['suggested_line']}")
        lines.append(f"理由：{issue['reason'] or '（模型未提供）'}")
        lines.append(f"置信度：{issue['confidence']:.2f}")
        lines.append("")
    return "\n".join(lines).rstrip() + "\n"


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Use Qwen text model to review speaker-label mistakes in dialogue file."
    )
    parser.add_argument("--dialogue-file", required=True, help="Path to dialogue txt file")
    parser.add_argument("--api-key", help="DashScope API key")
    parser.add_argument("--base-url", default=DEFAULT_BASE_URL, help="Qwen compatible-mode base URL")
    parser.add_argument("--model", default=DEFAULT_MODEL, help="Qwen model name")
    parser.add_argument("--background", default=DEFAULT_BACKGROUND, help="Background for prompt")
    parser.add_argument("--background-file", help="Read background prompt from UTF-8 file")
    parser.add_argument("--chunk-lines", type=int, default=220, help="Number of dialogue lines per chunk")
    parser.add_argument("--overlap", type=int, default=20, help="Chunk overlap line count")
    parser.add_argument("--max-issues-per-chunk", type=int, default=8, help="Max returned issues per chunk")
    parser.add_argument("--temperature", type=float, default=0.1, help="Sampling temperature")
    parser.add_argument("--timeout", type=int, default=120, help="HTTP timeout seconds")
    parser.add_argument("--output-json", help="Output review JSON path")
    parser.add_argument("--output-txt", help="Output readable report path")
    return parser.parse_args()


def main() -> int:
    args = parse_args()

    api_key = args.api_key or os.getenv("DASHSCOPE_API_KEY")
    if not api_key:
        print("Missing API key. Set DASHSCOPE_API_KEY or pass --api-key", file=sys.stderr)
        return 2

    dialogue_path = Path(args.dialogue_file)
    if not dialogue_path.exists():
        print(f"Dialogue file not found: {dialogue_path}", file=sys.stderr)
        return 2

    background = args.background
    if args.background_file:
        bg_path = Path(args.background_file)
        if not bg_path.exists():
            print(f"Background file not found: {bg_path}", file=sys.stderr)
            return 2
        background = read_text(bg_path).strip()

    entries = parse_dialogue_lines(dialogue_path)
    if not entries:
        print("No valid dialogue lines found (expect format: 角色：内容).", file=sys.stderr)
        return 1

    chunks = chunk_entries(entries, args.chunk_lines, args.overlap)
    all_issues: list[dict] = []

    for idx, chunk in enumerate(chunks, start=1):
        line_start = chunk[0]["line_number"]
        line_end = chunk[-1]["line_number"]
        print(f"Review chunk {idx}/{len(chunks)} (lines {line_start}-{line_end})...")

        messages = build_messages(
            background=background,
            entries_chunk=chunk,
            max_issues_per_chunk=args.max_issues_per_chunk,
        )

        try:
            content = call_qwen_chat(
                api_key=api_key,
                base_url=args.base_url,
                model=args.model,
                messages=messages,
                temperature=args.temperature,
                timeout=args.timeout,
            )
            result = extract_json_object(content)
        except Exception as exc:
            print(
                f"Chunk {idx} failed: {exc}. Continue with next chunk.",
                file=sys.stderr,
            )
            continue

        allowed_line_numbers = {item["line_number"] for item in chunk}
        issues = normalize_issues(result.get("issues", []), allowed_line_numbers)
        all_issues.extend(issues)

    deduped = dedupe_issues(all_issues)

    default_json = dialogue_path.with_name(dialogue_path.stem + "_qwen_review.json")
    default_txt = dialogue_path.with_name(dialogue_path.stem + "_qwen_review.txt")
    output_json = Path(args.output_json) if args.output_json else default_json
    output_txt = Path(args.output_txt) if args.output_txt else default_txt

    result_payload = {
        "source_file": str(dialogue_path.resolve()),
        "model": args.model,
        "base_url": args.base_url,
        "created_at_utc": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
        "note": "Review suggestions only. Original file is not modified.",
        "background": background,
        "total_dialogue_lines": len(entries),
        "issue_count": len(deduped),
        "issues": deduped,
    }

    json_path = write_json(output_json, result_payload)
    txt_report = build_text_report(deduped)
    txt_path = write_text(output_txt, txt_report)

    print(f"saved_json : {json_path}")
    print(f"saved_txt  : {txt_path}")
    print(f"issue_count: {len(deduped)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

