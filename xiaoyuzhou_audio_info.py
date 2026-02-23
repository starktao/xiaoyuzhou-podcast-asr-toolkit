import argparse
import html
import json
import re
import sys
from datetime import datetime, timezone
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import urlparse
from urllib.request import Request, urlopen


USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/122.0.0.0 Safari/537.36"
)


def fetch_html(url: str, timeout: int = 20) -> str:
    request = Request(url, headers={"User-Agent": USER_AGENT})
    with urlopen(request, timeout=timeout) as response:
        content_type = response.headers.get_content_charset() or "utf-8"
        raw = response.read()
    return raw.decode(content_type, errors="replace")


def find_next_data_json(html_text: str) -> dict | None:
    match = re.search(
        r'<script id="__NEXT_DATA__" type="application/json">(.*?)</script>',
        html_text,
        re.DOTALL,
    )
    if not match:
        return None

    json_text = html.unescape(match.group(1))
    try:
        return json.loads(json_text)
    except json.JSONDecodeError:
        return None


def get_nested(data: dict, path: tuple[str, ...], default=None):
    current = data
    for key in path:
        if not isinstance(current, dict) or key not in current:
            return default
        current = current[key]
    return current


def extract_meta_content(html_text: str, prop: str) -> str | None:
    pattern = rf'<meta[^>]+property="{re.escape(prop)}"[^>]+content="([^"]+)"'
    match = re.search(pattern, html_text)
    return html.unescape(match.group(1)) if match else None


def extract_title(html_text: str) -> str | None:
    match = re.search(r"<title>(.*?)</title>", html_text, re.DOTALL)
    if not match:
        return None
    return html.unescape(match.group(1)).strip()


def format_seconds(seconds: int | float | None) -> str | None:
    if seconds is None:
        return None
    try:
        total_seconds = int(seconds)
    except (ValueError, TypeError):
        return None

    hours, remainder = divmod(total_seconds, 3600)
    minutes, secs = divmod(remainder, 60)
    return f"{hours:02d}:{minutes:02d}:{secs:02d}"


def normalize_timestamp(value: str | None) -> str | None:
    if not value or not isinstance(value, str):
        return None

    iso_like = value.replace("Z", "+00:00")
    try:
        dt = datetime.fromisoformat(iso_like)
        return dt.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")
    except ValueError:
        return value


def extract_audio_info(page_url: str, html_text: str) -> dict:
    result = {
        "page_url": page_url,
        "episode_id": None,
        "episode_title": None,
        "podcast_title": None,
        "audio_url": None,
        "audio_ext": None,
        "duration_seconds": None,
        "duration_hms": None,
        "published_at": None,
        "source": None,
    }

    next_data = find_next_data_json(html_text)
    episode = get_nested(next_data or {}, ("props", "pageProps", "episode"), {}) or {}

    audio_url = (
        get_nested(episode, ("enclosure", "url"))
        or get_nested(episode, ("media", "source", "url"))
        or extract_meta_content(html_text, "og:audio")
    )

    result["episode_id"] = episode.get("eid") or episode.get("id")
    result["episode_title"] = episode.get("title") or extract_meta_content(html_text, "og:title")
    result["podcast_title"] = get_nested(episode, ("podcast", "title"))
    result["audio_url"] = audio_url
    result["duration_seconds"] = episode.get("duration")
    result["duration_hms"] = format_seconds(episode.get("duration"))
    result["published_at"] = normalize_timestamp(
        episode.get("pubDate")
        or episode.get("publishedAt")
        or extract_meta_content(html_text, "article:published_time")
    )

    if audio_url:
        audio_path = urlparse(audio_url).path
        result["audio_ext"] = audio_path.split(".")[-1].lower() if "." in audio_path else None

    if episode:
        result["source"] = "__NEXT_DATA__"
    elif result["audio_url"]:
        result["source"] = "og:audio"
    else:
        result["source"] = "not_found"

    if not result["episode_title"]:
        result["episode_title"] = extract_title(html_text)

    return result


def print_human_readable(info: dict) -> None:
    print(f"page_url        : {info['page_url']}")
    print(f"episode_id      : {info['episode_id']}")
    print(f"episode_title   : {info['episode_title']}")
    print(f"podcast_title   : {info['podcast_title']}")
    print(f"audio_url       : {info['audio_url']}")
    print(f"audio_ext       : {info['audio_ext']}")
    print(f"duration_seconds: {info['duration_seconds']}")
    print(f"duration_hms    : {info['duration_hms']}")
    print(f"published_at    : {info['published_at']}")
    print(f"source          : {info['source']}")


def make_output_path(info: dict, output_arg: str | None) -> Path:
    if output_arg:
        return Path(output_arg)

    episode_id = info.get("episode_id")
    if episode_id:
        return Path(f"audio_info_{episode_id}.json")
    return Path("audio_info.json")


def save_json_file(info: dict, output_path: Path) -> Path:
    if output_path.parent and str(output_path.parent) != ".":
        output_path.parent.mkdir(parents=True, exist_ok=True)

    with output_path.open("w", encoding="utf-8") as file_obj:
        json.dump(info, file_obj, ensure_ascii=False, indent=2)

    return output_path.resolve()


def make_audio_output_path(info: dict, output_arg: str | None) -> Path:
    if output_arg:
        return Path(output_arg)

    episode_id = info.get("episode_id") or "unknown"
    audio_ext = info.get("audio_ext") or "m4a"
    return Path(f"audio_{episode_id}.{audio_ext}")


def download_audio_file(audio_url: str, output_path: Path, timeout: int = 60) -> Path:
    if output_path.parent and str(output_path.parent) != ".":
        output_path.parent.mkdir(parents=True, exist_ok=True)

    request = Request(
        audio_url,
        headers={
            "User-Agent": USER_AGENT,
            "Referer": "https://www.xiaoyuzhoufm.com/",
        },
    )

    with urlopen(request, timeout=timeout) as response, output_path.open("wb") as file_obj:
        while True:
            chunk = response.read(1024 * 1024)
            if not chunk:
                break
            file_obj.write(chunk)

    return output_path.resolve()


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Extract audio information from a Xiaoyuzhou episode page."
    )
    parser.add_argument("url", help="Xiaoyuzhou episode URL")
    parser.add_argument(
        "--json",
        action="store_true",
        help="Print result in JSON format",
    )
    parser.add_argument(
        "--output",
        help="Save JSON to this file path (default: auto-generated filename)",
    )
    parser.add_argument(
        "--save-audio",
        action="store_true",
        help="Download episode audio file",
    )
    parser.add_argument(
        "--audio-output",
        help="Save audio to this file path (default: auto-generated filename)",
    )
    args = parser.parse_args()

    try:
        html_text = fetch_html(args.url)
        info = extract_audio_info(args.url, html_text)
    except HTTPError as exc:
        print(f"HTTP error: {exc.code} {exc.reason}", file=sys.stderr)
        return 2
    except URLError as exc:
        print(f"URL error: {exc.reason}", file=sys.stderr)
        return 2
    except TimeoutError:
        print("Timeout error: request timed out", file=sys.stderr)
        return 2

    try:
        output_path = make_output_path(info, args.output)
        saved_path = save_json_file(info, output_path)
    except OSError as exc:
        print(f"File write error: {exc}", file=sys.stderr)
        return 2

    saved_audio_path = None

    if args.save_audio:
        if not info.get("audio_url"):
            print("Audio URL not found. Cannot download audio file.", file=sys.stderr)
            print(f"Saved JSON: {saved_path}", file=sys.stderr)
            return 1

        try:
            audio_output_path = make_audio_output_path(info, args.audio_output)
            saved_audio_path = download_audio_file(info["audio_url"], audio_output_path)
        except HTTPError as exc:
            print(f"Audio download HTTP error: {exc.code} {exc.reason}", file=sys.stderr)
            return 2
        except URLError as exc:
            print(f"Audio download URL error: {exc.reason}", file=sys.stderr)
            return 2
        except OSError as exc:
            print(f"Audio file write error: {exc}", file=sys.stderr)
            return 2

    if args.json:
        print(json.dumps(info, ensure_ascii=False, indent=2))
        print(f"Saved JSON: {saved_path}", file=sys.stderr)
        if saved_audio_path:
            print(f"Saved audio: {saved_audio_path}", file=sys.stderr)
    else:
        print_human_readable(info)
        print(f"saved_json      : {saved_path}")
        if saved_audio_path:
            print(f"saved_audio     : {saved_audio_path}")

    if not info.get("audio_url"):
        print("Audio URL not found. Page format may have changed or login is required.", file=sys.stderr)
        print(f"Saved JSON: {saved_path}", file=sys.stderr)
        return 1

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
