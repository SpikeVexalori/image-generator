#!/usr/bin/env python3
"""Generate images with duck.ai (model gpt-6-luna) through the web chat endpoint.

Protocol (reverse-engineered from captured traffic and verified against duck.ai):
  1. GET  https://duck.ai/                       -> data-version-tag + data-version-sha
                                                    => x-fe-version
  2. GET  https://duck.ai/duckchat/v1/status     -> x-vqd-hash-1 header (JS challenge)
  3. Solve the JS challenge with Node + jsdom (challenge_solver.js)
  4. SHA-256 each client hash and pack base64(JSON) into X-Vqd-Hash-1
  5. POST https://duck.ai/duckchat/v1/chat       -> SSE (text/event-stream)
  6. Read the successful GenerateImage event (status == "success" + b64Image) and save it.

Usage:
    python duckai_image.py
    python duckai_image.py --prompt "create any image" --model gpt-6-luna

Requirements: Python 3.10+ with requests; Node.js 22.22+ or 24.15+ and jsdom
(run `npm install` in the script directory).
"""
from __future__ import annotations

import argparse
import base64
import hashlib
import json
import os
import re
import struct
import subprocess
import sys
import time
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any

import requests

# Make stdout/stderr UTF-8 on Windows consoles that use a legacy code page.
for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

BASE = "https://duck.ai"
STATUS_URL = f"{BASE}/duckchat/v1/status"
CHAT_URL = f"{BASE}/duckchat/v1/chat"

DEFAULT_USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/159.0.0.0 Safari/537.36"
)
ACCEPT_LANGUAGE = "en-US,en;q=0.9"
DEFAULT_MODEL = "gpt-6-luna"
DEFAULT_PROMPT = "create any image"
DEFAULT_SOLVER = Path(__file__).resolve().parent / "challenge_solver.js"
SOLVER_MARKER = "@@DUCKAI_RESULT@@"
RETRYABLE_STATUS = {408, 418, 425, 429, 500, 502, 503, 504}
# duck.ai scores requests for abuse: every HTTP 418 extends the cooldown, so
# back off long enough (30s, 60s) instead of retrying quickly.
RETRY_DELAYS = (30.0, 60.0)
META_STACK = (
    "Error\n"
    "at l (https://duck.ai/dist/duckai-dist/entry.duckai.js:2:2129171)\n"
    "at async https://duck.ai/dist/duckai-dist/entry.duckai.js:2:1859809"
)


class DuckAIError(RuntimeError):
    def __init__(self, message: str, *, status: int | None = None, retryable: bool = False):
        super().__init__(message)
        self.status = status
        self.retryable = retryable


def log(message: str) -> None:
    print(message, flush=True)


def b64_text(data: bytes) -> str:
    return base64.b64encode(data).decode("ascii")


def b64_json(obj: Any) -> str:
    raw = json.dumps(obj, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    return b64_text(raw)


def sha256_b64(text: str) -> str:
    return b64_text(hashlib.sha256(text.encode("utf-8")).digest())


def http_error(prefix: str, response: requests.Response) -> DuckAIError:
    body = (response.text or "").strip().replace("\n", " ")[:500]
    message = f"{prefix}: HTTP {response.status_code}"
    if body:
        message += f" — {body}"
    return DuckAIError(
        message,
        status=response.status_code,
        retryable=response.status_code in RETRYABLE_STATUS,
    )


def bootstrap(session: requests.Session, timeout: float) -> str:
    """GET the homepage and read the frontend build version for x-fe-version."""
    try:
        response = session.get(
            BASE + "/",
            headers={
                "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
                "Accept-Language": ACCEPT_LANGUAGE,
                "Cache-Control": "no-store",
            },
            timeout=timeout,
        )
    except requests.RequestException as exc:
        raise DuckAIError(f"Failed to load the duck.ai homepage: {exc}", retryable=True) from exc

    if response.status_code != 200:
        raise http_error("Failed to load the duck.ai homepage", response)

    tag = re.search(r'data-version-tag="([^"]+)"', response.text)
    sha = re.search(r'data-version-sha="([^"]+)"', response.text)
    if not (tag and sha):
        raise DuckAIError(
            "Could not find data-version-tag/data-version-sha in the duck.ai HTML"
            " (the frontend may have changed).",
            retryable=True,
        )
    return f"{tag.group(1)}-{sha.group(1)}"


def fetch_challenge(session: requests.Session, fe_version: str, timeout: float) -> str:
    """GET /duckchat/v1/status and return the JS challenge (base64 in x-vqd-hash-1)."""
    try:
        response = session.get(
            STATUS_URL,
            headers={
                "x-vqd-accept": "1",
                "Cache-Control": "no-store",
                "x-fe-version": fe_version,
                "Origin": BASE,
                "Referer": BASE + "/",
                "Accept": "*/*",
            },
            timeout=timeout,
        )
    except requests.RequestException as exc:
        raise DuckAIError(f"Failed to call /duckchat/v1/status: {exc}", retryable=True) from exc

    if response.status_code != 200:
        raise http_error("Failed to fetch a challenge from /status", response)

    raw = response.headers.get("x-vqd-hash-1")
    if not raw:
        raise DuckAIError(
            "Server did not return the x-vqd-hash-1 header"
            " (duck.ai may have changed its protocol).",
            retryable=True,
        )
    try:
        decoded = base64.b64decode(raw + "=" * (-len(raw) % 4))
        return decoded.decode("utf-8", "replace")
    except Exception as exc:
        raise DuckAIError(f"Could not decode the base64 challenge: {exc}", retryable=True) from exc


def solve_challenge(source: str, solver_path: Path, user_agent: str) -> dict[str, Any]:
    """Run the JS challenge in Node + jsdom and return the raw challenge result."""
    if not solver_path.is_file():
        raise DuckAIError(f"Challenge solver not found: {solver_path}")

    node_bin = os.environ.get("DUCKAI_NODE", "node")
    try:
        proc = subprocess.run(
            [node_bin, str(solver_path), user_agent],
            input=source,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=90,
            cwd=str(solver_path.parent),
        )
    except FileNotFoundError as exc:
        raise DuckAIError(
            "Node.js was not found in PATH. Install Node.js 22.22+ or 24.15+"
            " (or set DUCKAI_NODE to the node executable).",
        ) from exc
    except subprocess.TimeoutExpired as exc:
        raise DuckAIError(
            "Node timed out while solving the challenge after 90 seconds.",
            retryable=True,
        ) from exc

    stdout = proc.stdout or ""
    marker_pos = stdout.rfind(SOLVER_MARKER)
    if marker_pos == -1:
        detail = (proc.stderr or stdout).strip()[:700]
        hint = ""
        if "Cannot find module 'jsdom'" in detail:
            hint = " — run `npm install` in the script directory."
        raise DuckAIError(
            f"Challenge solver produced no result (exit {proc.returncode}){hint}: {detail}",
            retryable=True,
        )

    payload = stdout[marker_pos + len(SOLVER_MARKER):].strip().splitlines()
    if not payload:
        raise DuckAIError("Challenge solver returned an empty result.", retryable=True)
    try:
        result = json.loads(payload[0])
    except json.JSONDecodeError as exc:
        raise DuckAIError(
            f"Challenge solver output is not valid JSON: {exc}",
            retryable=True,
        ) from exc

    if not isinstance(result, dict):
        raise DuckAIError("Challenge solver returned an unexpected result type.", retryable=True)
    if "__error" in result:
        raise DuckAIError(
            f"Challenge solver failed: {str(result['__error'])[:700]}",
            retryable=True,
        )
    return result


def build_proof(solved: dict[str, Any]) -> str:
    """Hash client_hashes and pack the base64(JSON) proof for X-Vqd-Hash-1."""
    server_hashes = solved.get("server_hashes")
    client_hashes = solved.get("client_hashes")
    # Challenge v4 has 3 hash pairs and v5 has 6; never hard-code the count.
    if (
        not isinstance(server_hashes, list)
        or not server_hashes
        or not all(isinstance(value, str) for value in server_hashes)
    ):
        raise DuckAIError("Challenge is missing a valid server_hashes list.", retryable=True)
    if (
        not isinstance(client_hashes, list)
        or not client_hashes
        or not all(isinstance(value, str) for value in client_hashes)
    ):
        raise DuckAIError("Challenge is missing a valid client_hashes list.", retryable=True)
    if len(server_hashes) != len(client_hashes):
        raise DuckAIError(
            f"server_hashes ({len(server_hashes)}) and client_hashes"
            f" ({len(client_hashes)}) must have the same length.",
            retryable=True,
        )

    meta = dict(solved.get("meta") or {})
    meta.update({"origin": BASE, "stack": META_STACK, "duration": "58"})

    proof = {
        "server_hashes": server_hashes,
        "client_hashes": [sha256_b64(value) for value in client_hashes],
        "signals": solved.get("signals") if isinstance(solved.get("signals"), dict) else {},
        "meta": meta,
    }
    return b64_json(proof)


def build_chat_headers(fe_version: str, proof: str, user_agent: str) -> dict[str, str]:
    now_ms = int(time.time() * 1000)
    signals = {
        "start": now_ms,
        "events": [{"name": "action", "delta": 1200, "trusted": True}],
        "end": 1500,
    }
    chrome_version = re.search(r"Chrome/(\d+)", user_agent)
    chrome_major = chrome_version.group(1) if chrome_version else "159"
    sec_ch_ua = (
        f'"Google Chrome";v="{chrome_major}", "Not/A)Brand";v="8", '
        f'"Chromium";v="{chrome_major}"'
    )
    return {
        "Content-Type": "application/json",
        "Accept": "text/event-stream",
        "Origin": BASE,
        "Referer": BASE + "/",
        "x-fe-version": fe_version,
        "x-fe-signals": b64_json(signals),
        "X-Vqd-Hash-1": proof,
        "x-ddg-journey-id": uuid.uuid4().hex,
        "x-duckai-response-id": str(uuid.uuid4()),
        "x-duckai-continuation": "resubmit-context",
        "x-duckai-tool-approval": "web-search",
        "x-duckai-consent-purposes": "user-location,image-generation,web-search,url-fetch",
        "sec-ch-ua": sec_ch_ua,
        "sec-ch-ua-mobile": "?0",
        "sec-ch-ua-platform": '"Windows"',
        "Sec-Fetch-Site": "same-origin",
        "Sec-Fetch-Mode": "cors",
        "Sec-Fetch-Dest": "empty",
    }


def read_sse(response: requests.Response) -> tuple[dict[str, Any] | None, str]:
    """Read the SSE stream and return (final image event or None, assistant text)."""
    image_data: dict[str, Any] | None = None
    text_parts: list[str] = []

    for raw_line in response.iter_lines(chunk_size=8192):
        if not raw_line:
            continue
        line = raw_line.strip()
        if not line.startswith(b"data:"):
            continue
        payload = line[5:].strip()

        if payload == b"[DONE]":
            break
        if payload == b"[PING]":
            continue
        if payload.startswith(b"[CHAT_TITLE:"):
            title = payload[len(b"[CHAT_TITLE:"):-1].decode("utf-8", "replace")
            log(f"  Chat title: {title}")
            continue
        if payload.startswith(b"["):
            continue

        try:
            event = json.loads(payload.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            continue
        if not isinstance(event, dict):
            continue

        role = event.get("role")
        if role == "ui-component":
            data = event.get("data")
            if not isinstance(data, dict):
                continue
            data_type = data.get("type")
            if data_type == "image-title":
                log(f"  Creating image: {data.get('title', '')}")
            elif data_type == "image-partial":
                log("  Received a partial image preview, waiting for the final image...")
            elif data.get("b64Image"):
                status = data.get("status")
                if status in ("success", "completed", "complete") or (
                    status is None and data_type != "image-partial"
                ):
                    image_data = data
                    log("  Received final image from the GenerateImage tool.")
                elif status:
                    log(f"  Ignoring image event with status={status!r}.")

        elif role == "tool-invocation":
            state = event.get("state")
            tool = event.get("toolName")
            if state == "call":
                hint = ""
                raw_args = event.get("toolArguments")
                try:
                    parsed = json.loads(raw_args) if isinstance(raw_args, str) else raw_args
                    if isinstance(parsed, dict):
                        hint = str(parsed.get("imageGenPrompt") or "")
                except Exception:
                    pass
                log(f"  Tool call: {tool}" + (f" — {hint[:160]}" if hint else ""))
            elif state == "result":
                log(f"  Tool result: {event.get('result')}")

        message = event.get("message")
        if isinstance(message, str) and message:
            text_parts.append(message)

    return image_data, "".join(text_parts)


def sniff_image_extension(blob: bytes) -> str | None:
    if blob.startswith(b"\xff\xd8\xff"):
        return "jpg"
    if blob.startswith(b"\x89PNG\r\n\x1a\n"):
        return "png"
    if blob[:4] == b"RIFF" and blob[8:12] == b"WEBP":
        return "webp"
    if blob[:6] in (b"GIF87a", b"GIF89a"):
        return "gif"
    return None


def image_dimensions(blob: bytes, ext: str) -> tuple[int, int] | None:
    """Read actual dimensions from the image header (SSE metadata may be inaccurate)."""
    try:
        if ext == "png" and len(blob) >= 24:
            width, height = struct.unpack(">II", blob[16:24])
            return int(width), int(height)
        if ext == "gif" and len(blob) >= 10:
            width, height = struct.unpack("<HH", blob[6:10])
            return int(width), int(height)
        if ext == "jpg":
            pos = 2
            size = len(blob)
            while pos + 4 <= size:
                if blob[pos] != 0xFF:
                    pos += 1
                    continue
                while pos < size and blob[pos] == 0xFF:
                    pos += 1
                if pos >= size:
                    break
                marker = blob[pos]
                pos += 1
                if marker in (0xD8, 0xD9) or 0xD0 <= marker <= 0xD7:
                    continue
                if pos + 2 > size:
                    break
                segment_length = struct.unpack(">H", blob[pos:pos + 2])[0]
                if marker in (0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6, 0xC7, 0xC9, 0xCA, 0xCB, 0xCD, 0xCE, 0xCF):
                    if pos + 7 <= size:
                        height, width = struct.unpack(">HH", blob[pos + 3:pos + 7])
                        return int(width), int(height)
                    break
                if segment_length < 2:
                    break
                pos += segment_length
    except Exception:
        return None
    return None


def decode_image(data: dict[str, Any]) -> tuple[bytes, str, dict[str, Any]]:
    encoded = data.get("b64Image")
    if not isinstance(encoded, str) or not encoded:
        raise DuckAIError("Image event has no b64Image data.")
    if encoded.startswith("data:") and "," in encoded:
        encoded = encoded.split(",", 1)[1]
    try:
        blob = base64.b64decode(encoded)
    except Exception as exc:
        raise DuckAIError(f"Could not decode the base64 image: {exc}") from exc
    if not blob:
        raise DuckAIError("Image data is empty.")
    ext = sniff_image_extension(blob)
    if ext is None:
        raise DuckAIError("Decoded data does not have a valid image signature (JPEG/PNG/WebP/GIF).")
    return blob, ext, data


def save_image(out_dir: Path, model: str, blob: bytes, ext: str) -> Path:
    out_dir = out_dir.expanduser().resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    safe_model = re.sub(r"[^A-Za-z0-9._-]+", "-", model).strip("-") or "model"
    stamp = datetime.now().astimezone().strftime("%Y%m%d_%H%M%S")

    for index in range(1000):
        suffix = "" if index == 0 else f"_{index}"
        path = out_dir / f"duckai_{safe_model}_{stamp}{suffix}.{ext}"
        try:
            with open(path, "xb") as handle:
                handle.write(blob)
            return path
        except FileExistsError:
            continue
    raise DuckAIError("Could not allocate a unique image filename in the output directory.")


def attempt_once(
    prompt: str,
    model: str,
    timeout: float,
    solver_path: Path,
    user_agent: str,
) -> tuple[bytes, str, dict[str, Any]]:
    with requests.Session() as session:
        session.headers.update({"User-Agent": user_agent, "Accept-Language": ACCEPT_LANGUAGE})

        fe_version = bootstrap(session, min(timeout, 60.0))
        challenge_js = fetch_challenge(session, fe_version, min(timeout, 60.0))
        solved = solve_challenge(challenge_js, solver_path, user_agent)
        proof = build_proof(solved)
        headers = build_chat_headers(fe_version, proof, user_agent)

        body = {
            "model": model,
            "messages": [
                {"role": "user", "content": [{"type": "text", "text": prompt}]}
            ],
            "canUseTools": True,
            "reasoningEffort": "none",
            "canUseApproxLocation": None,
            "canDelegateImageGeneration": None,
            "replySuggestionsVersion": 1,
            "canShowGreeting": False,
        }

        try:
            response = session.post(
                CHAT_URL,
                headers=headers,
                json=body,
                stream=True,
                timeout=(20.0, timeout),
            )
        except requests.RequestException as exc:
            raise DuckAIError(
                f"Connection error while POSTing to /duckchat/v1/chat: {exc}",
                retryable=True,
            ) from exc

        with response:
            if response.status_code != 200:
                raise http_error("POST /duckchat/v1/chat failed", response)

            content_type = response.headers.get("Content-Type", "")
            if "text/event-stream" not in content_type.lower():
                text = (response.text or "")[:500].strip().replace("\n", " ")
                raise DuckAIError(
                    f"Server returned {content_type!r} instead of SSE: {text}",
                    retryable=True,
                )

            try:
                image_data, assistant_text = read_sse(response)
            except requests.RequestException as exc:
                raise DuckAIError(f"SSE stream was interrupted: {exc}", retryable=True) from exc

    if image_data is None:
        message = "Model did not return an image (no successful GenerateImage event)."
        if assistant_text.strip():
            message += f" Model response: {assistant_text.strip()[:600]}"
        raise DuckAIError(message, retryable=False)

    return decode_image(image_data)


def generate_image(
    *,
    prompt: str,
    model: str,
    out_dir: Path,
    attempts: int,
    timeout: float,
    solver_path: Path,
    user_agent: str,
) -> tuple[Path, bytes, dict[str, Any]]:
    if not solver_path.is_file():
        raise DuckAIError(f"Challenge solver not found: {solver_path}")

    last_error: DuckAIError | None = None
    for attempt in range(1, attempts + 1):
        log(f"[*] Attempt {attempt}/{attempts}: fetching a fresh challenge and sending the prompt to {model}...")
        try:
            blob, ext, info = attempt_once(prompt, model, timeout, solver_path, user_agent)
            path = save_image(out_dir, model, blob, ext)
            return path, blob, info
        except requests.RequestException as exc:
            last_error = DuckAIError(f"Network error: {exc}", retryable=True)
        except DuckAIError as exc:
            last_error = exc

        if not last_error.retryable or attempt == attempts:
            break
        delay = RETRY_DELAYS[min(attempt - 1, len(RETRY_DELAYS) - 1)]
        log(f"[!] {last_error}")
        log(f"[!] duck.ai may be rate-limiting this client; retrying with a fresh challenge in {delay:.0f}s...")
        time.sleep(delay)

    assert last_error is not None
    if attempts > 1 and last_error.retryable:
        raise DuckAIError(
            f"Failed after {attempts} attempts. Last error: {last_error}",
            status=last_error.status,
        )
    raise last_error


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Generate an image with duck.ai through /duckchat/v1/chat (default model: gpt-6-luna).",
        formatter_class=argparse.ArgumentDefaultsHelpFormatter,
    )
    parser.add_argument("--prompt", default=DEFAULT_PROMPT, help="Prompt to send to the model.")
    parser.add_argument("--model", default=DEFAULT_MODEL, help="duck.ai model to use.")
    parser.add_argument(
        "--out-dir",
        default=str(Path.cwd()),
        help="Directory to save the image in (defaults to the current directory).",
    )
    parser.add_argument(
        "--attempts",
        type=int,
        default=3,
        help="Attempts for 418/429/5xx errors (waits 30s, then 60s between tries).",
    )
    parser.add_argument("--timeout", type=float, default=180.0, help="Stream read timeout in seconds.")
    parser.add_argument("--solver", default=str(DEFAULT_SOLVER), help="Path to challenge_solver.js.")
    parser.add_argument(
        "--user-agent",
        default=os.environ.get("DUCKAI_USER_AGENT", DEFAULT_USER_AGENT),
        help="Desktop Chrome User-Agent string (or set DUCKAI_USER_AGENT).",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    prompt = args.prompt.strip()
    if not prompt:
        print("[ERROR] Prompt must not be empty.", file=sys.stderr)
        return 2
    if args.attempts < 1:
        print("[ERROR] --attempts must be >= 1.", file=sys.stderr)
        return 2
    if args.timeout <= 0:
        print("[ERROR] --timeout must be > 0.", file=sys.stderr)
        return 2
    user_agent = args.user_agent.strip()
    if not user_agent:
        print("[ERROR] --user-agent must not be empty.", file=sys.stderr)
        return 2

    log(f"[*] Model : {args.model}")
    log(f"[*] Prompt: {prompt}")
    log(f"[*] Output: {Path(args.out_dir).expanduser().resolve()}")

    try:
        path, blob, info = generate_image(
            prompt=prompt,
            model=args.model,
            out_dir=Path(args.out_dir),
            attempts=args.attempts,
            timeout=args.timeout,
            solver_path=Path(args.solver),
            user_agent=user_agent,
        )
    except DuckAIError as exc:
        print(f"[ERROR] {exc}", file=sys.stderr)
        return 1

    details = [f"{len(blob):,} bytes"]
    dimensions = image_dimensions(blob, sniff_image_extension(blob) or "")
    if dimensions:
        details.append(f"{dimensions[0]}x{dimensions[1]}")
    if info.get("imageModelDisplayName"):
        details.append(str(info["imageModelDisplayName"]))
    log(f"[OK] Saved image ({', '.join(details)}): {path}")
    print(f"SAVED_IMAGE={path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
