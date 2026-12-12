#!/usr/bin/env python3
"""Generate an offline multi-era camera-locked comparison viewer using Pollinations.

Creates a self-contained local bundle containing:
  - epoch-lens.html    (offline before/after curtain slider + timeline crossfade viewer)
  - 00-original.png    (in photo mode, copy of the input anchor photo)
  - 01-<era>.png ...   (chained era images keeping the same camera framing)
  - report.md          (eras, prompts, similarity scores, and Pollen cost estimate)
  - verification.json  (machine-readable audit log of similarity checks and retries)

Uses Python 3 standard library ONLY (no external packages required).
"""

from __future__ import annotations

import argparse
import base64
import datetime as dt
import html
import json
import math
import mimetypes
import os
import re
import shutil
import struct
import sys
import unicodedata
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

API_BASE = "https://gen.pollinations.ai"
TEXT_ENDPOINT = f"{API_BASE}/v1/chat/completions"
IMAGE_GEN_ENDPOINT = f"{API_BASE}/v1/images/generations"
IMAGE_EDIT_ENDPOINT = f"{API_BASE}/v1/images/edits"
EMBED_ENDPOINT = f"{API_BASE}/v1/embeddings"

# All default models verified paid_only=false on https://gen.pollinations.ai/models (2026-12-12)
DEFAULT_TEXT_MODEL = "openai/gpt-5.4-nano"
DEFAULT_IMAGE_MODEL = "tongyi-mai/z-image-turbo"
DEFAULT_EDIT_MODEL = "black-forest-labs/flux.2-klein-4b"
DEFAULT_EMBED_MODEL = "cohere/embed-v4.0"

DEFAULT_ERAS = ["1920", "1970", "2026", "2126"]
DEFAULT_STYLE = "photorealistic architectural and street photography, natural lighting"
DEFAULT_SIZE = "1024x768"
DEFAULT_IMAGE_FORMAT = "png"
DEFAULT_EMBED_DIMENSIONS = 1024
DEFAULT_MIN_SIM_PREV = 0.55
DEFAULT_MIN_SIM_ANCHOR = 0.45
DEFAULT_TIMEOUT = 150

USER_AGENT = "epoch-lens/1.0.0 (+https://agentskills.io)"

POLLI_CREDENTIALS_REL_PATH = Path(".pollinations") / "credentials.json"
AUTH_SOURCE_POLLI = "polli"
AUTH_SOURCE_ENV = "env"
AUTH_SOURCE_NONE = "none"

# Verified catalog unit prices in Pollen (2026-12-12, https://gen.pollinations.ai/models)
CATALOG_PRICING: dict[str, dict[str, float]] = {
    "openai/gpt-5.4-nano": {
        "prompt_text_token": 0.00000015,
        "completion_text_token": 0.0000009375,
    },
    "openai/gpt-5.4-mini": {
        "prompt_text_token": 0.0000005625,
        "completion_text_token": 0.000003375,
    },
    "deepseek/deepseek-v4.1-flash": {
        "prompt_text_token": 0.00000015,
        "completion_text_token": 0.0000006,
    },
    "tongyi-mai/z-image-turbo": {
        "flat_image": 0.004,
    },
    "black-forest-labs/flux.1-schnell": {
        "flat_image": 0.002,
    },
    "black-forest-labs/flux.2-klein-4b": {
        "flat_image": 0.005,
    },
    "black-forest-labs/flux.1-kontext-pro": {
        "flat_image": 0.03,
    },
    "black-forest-labs/flux.2-flex": {
        "flat_image": 0.0375,
    },
    "cohere/embed-v4.0": {
        "prompt_text_token": 0.00000009,
        "prompt_image_token": 0.0000003525,
        "est_image_tokens": 1600.0,
    },
}

MEDIA_TYPE_TO_EXT = {
    "image/png": "png",
    "image/jpeg": "jpg",
    "image/jpg": "jpg",
    "image/webp": "webp",
    "image/gif": "gif",
}

EXT_TO_MEDIA_TYPE = {
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".webp": "image/webp",
    ".gif": "image/gif",
}


class EpochLensError(Exception):
    """Readable error raised when configuration, files, or API calls fail."""


def slugify(text: str, max_len: int = 44, fallback: str | None = None) -> str:
    """Create a filesystem-safe slug from a theme or era label."""
    normalized = unicodedata.normalize("NFKD", text)
    cleaned = normalized.replace("'", "").replace("\u2019", "")
    ascii_text = cleaned.encode("ascii", "ignore").decode("ascii").lower()
    slug = re.sub(r"[^a-z0-9]+", "-", ascii_text).strip("-")
    if len(slug) > max_len:
        slug = slug[:max_len].rstrip("-")
    if not slug:
        if fallback:
            return fallback
        stamp = dt.datetime.now(dt.timezone.utc).strftime("%Y%m%d-%H%M%S")
        slug = f"epoch-{stamp}"
    return slug


def validate_size(size: str) -> str:
    """Validate WxH image dimension strings (e.g., 1024x768) or 'auto'."""
    cleaned = size.strip().lower()
    if cleaned == "auto":
        return "auto"
    match = re.fullmatch(r"(\d+)x(\d+)", cleaned)
    if not match:
        raise argparse.ArgumentTypeError(
            f"Invalid --size {size!r}. Expected WIDTHxHEIGHT (e.g., 1024x768) or 'auto'."
        )
    width, height = int(match.group(1)), int(match.group(2))
    if width < 64 or height < 64 or width > 8192 or height > 8192:
        raise argparse.ArgumentTypeError(
            f"Invalid --size {size!r}. Width and height must each be between 64 and 8192."
        )
    return f"{width}x{height}"


def parse_eras_arg(raw: str | None) -> tuple[list[str], bool]:
    """Parse --eras value. Returns (eras_list, auto_plan_eras)."""
    if raw is None:
        return list(DEFAULT_ERAS), False
    cleaned = raw.strip()
    if cleaned.lower() == "auto":
        return list(DEFAULT_ERAS), True
    eras = [part.strip() for part in cleaned.split(",") if part.strip()]
    if len(eras) < 2:
        raise EpochLensError(
            "Please provide at least 2 comma-separated eras (e.g. --eras '1920,1970,2026,2126') or --eras auto."
        )
    if len(eras) > 8:
        raise EpochLensError("Please specify at most 8 eras per run to keep chained edits focused.")
    return eras, False


def detect_media_type(path: Path, raw_bytes: bytes | None = None) -> str:
    """Detect image MIME type from magic bytes or file extension."""
    if raw_bytes:
        if raw_bytes.startswith(b"\x89PNG\r\n\x1a\n"):
            return "image/png"
        if raw_bytes.startswith(b"\xff\xd8\xff"):
            return "image/jpeg"
        if raw_bytes[:4] == b"RIFF" and raw_bytes[8:12] == b"WEBP":
            return "image/webp"
        if raw_bytes.startswith((b"GIF87a", b"GIF89a")):
            return "image/gif"
    ext = path.suffix.lower()
    if ext in EXT_TO_MEDIA_TYPE:
        return EXT_TO_MEDIA_TYPE[ext]
    guessed, _ = mimetypes.guess_type(str(path))
    if guessed and guessed.startswith("image/"):
        return guessed
    return "image/png"


def bytes_to_data_uri(raw_bytes: bytes, media_type: str) -> str:
    """Encode image bytes as a base64 data URI."""
    b64 = base64.b64encode(raw_bytes).decode("ascii")
    return f"data:{media_type};base64,{b64}"


def load_polli_cli_token() -> str | None:
    """Read the Bearer token stored by `polli auth login`, if present."""
    try:
        creds_path = Path.home() / POLLI_CREDENTIALS_REL_PATH
        if not creds_path.is_file():
            return None
        data = json.loads(creds_path.read_text(encoding="utf-8"))
    except (OSError, RuntimeError, UnicodeDecodeError, json.JSONDecodeError):
        return None
    if not isinstance(data, dict):
        return None
    token = data.get("apiKey")
    if isinstance(token, str) and token.strip():
        return token.strip()
    return None


def resolve_auth() -> tuple[str | None, str]:
    """Resolve the Pollinations Bearer credential and its source name.

    Resolution order:
      1. polli CLI sign-in (~/.pollinations/credentials.json -> "apiKey")
      2. POLLINATIONS_API_KEY environment variable (fallback)
    """
    polli_token = load_polli_cli_token()
    if polli_token:
        return polli_token, AUTH_SOURCE_POLLI

    env_key = os.environ.get("POLLINATIONS_API_KEY", "").strip()
    if env_key:
        return env_key, AUTH_SOURCE_ENV

    return None, AUTH_SOURCE_NONE


def print_auth_instructions() -> None:
    """Print actionable auth instructions when no Pollinations credential is present."""
    message = (
        "Error: No Pollinations authentication found.\n"
        "\n"
        "Recommended — sign in with the Pollinations CLI (uses Pollinations Pay /\n"
        "Bring Your Own Pollen, no manual API key creation needed):\n"
        "  1. Install the CLI (requires Node.js 20+):\n"
        "       npm install -g @pollinations/cli\n"
        "  2. Sign in via browser device authorization:\n"
        "       polli auth login\n"
        "     (For headless/agent environments: polli --json auth login --no-browser)\n"
        "  3. Re-run this command.\n"
        "\n"
        "Alternative — set a secret API key ('sk_...') via environment variable:\n"
        "  1. Create a secret key at https://enter.pollinations.ai/keys\n"
        "  2. Export it in your shell:\n"
        '       export POLLINATIONS_API_KEY="sk_your_secret_key_here"\n'
        "  3. Re-run this command.\n"
        "\n"
        "Tip: Pass --dry-run to preview all planned requests without signing in or spending Pollen."
    )
    print(message, file=sys.stderr)


def format_http_error(step_label: str, err: urllib.error.HTTPError) -> str:
    """Format a Pollinations HTTP error into a concise, actionable message."""
    raw_body = ""
    try:
        raw_body = err.read().decode("utf-8", errors="replace").strip()
    except Exception:
        pass

    code_str = ""
    detail = raw_body
    fix_url = ""

    if raw_body:
        try:
            parsed = json.loads(raw_body)
            error_obj = parsed.get("error") if isinstance(parsed, dict) else None
            if isinstance(error_obj, dict):
                code_str = str(error_obj.get("code") or "")
                detail = str(error_obj.get("message") or raw_body)
                fix_url = str(error_obj.get("fixUrl") or "")
            elif isinstance(parsed, dict) and parsed.get("message"):
                detail = str(parsed["message"])
        except json.JSONDecodeError:
            if len(detail) > 300:
                detail = detail[:300] + "..."

    hints = {
        400: "Check model IDs or parameters against https://gen.pollinations.ai/models.",
        401: "Your Pollinations credential was rejected or expired. Re-run 'polli auth login', or verify POLLINATIONS_API_KEY is a valid secret key (sk_...).",
        402: "Your key budget or Pollen balance is insufficient for this request.",
        403: "Your API key lacks permission for this endpoint or model.",
        422: "The request was rejected by content policy. Try rephrasing the scene or eras.",
        429: "Rate limit exceeded. Wait briefly and retry.",
        500: "Pollinations server error. Retry in a moment.",
        502: "Upstream model provider failed. Retry or try an alternate model.",
        503: "Upstream model provider is temporarily unavailable. Retry or try an alternate model.",
    }

    parts = [f"{step_label} failed with HTTP {err.code}"]
    if code_str:
        parts[0] += f" ({code_str})"
    if detail:
        parts.append(f"  Message: {detail}")
    retry_after = err.headers.get("Retry-After") if err.headers else None
    if retry_after:
        parts.append(f"  Retry-After: {retry_after}s")
    if fix_url:
        parts.append(f"  Resolve at: {fix_url}")
    if err.code in hints:
        parts.append(f"  Hint: {hints[err.code]}")
    return "\n".join(parts)


def http_post_json(
    url: str,
    payload: dict[str, Any],
    api_key: str,
    timeout: int,
    step_label: str,
) -> tuple[bytes, str]:
    """Send an authenticated JSON POST request to gen.pollinations.ai."""
    data = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=data,
        method="POST",
        headers={
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
            "User-Agent": USER_AGENT,
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            content_type = (resp.headers.get("Content-Type") or "").split(";")[0].strip().lower()
            return resp.read(), content_type
    except urllib.error.HTTPError as err:
        raise EpochLensError(format_http_error(step_label, err)) from err
    except urllib.error.URLError as err:
        raise EpochLensError(f"{step_label} failed due to a network error: {err.reason}") from err
    except TimeoutError as err:
        raise EpochLensError(
            f"{step_label} timed out after {timeout}s. Retry or increase --timeout."
        ) from err


def http_get_bytes(url: str, timeout: int, step_label: str) -> tuple[bytes, str]:
    """Download binary media returned by a Pollinations image response URL."""
    req = urllib.request.Request(url, method="GET", headers={"User-Agent": USER_AGENT})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            content_type = (resp.headers.get("Content-Type") or "").split(";")[0].strip().lower()
            return resp.read(), content_type
    except urllib.error.HTTPError as err:
        raise EpochLensError(format_http_error(step_label, err)) from err
    except urllib.error.URLError as err:
        raise EpochLensError(
            f"{step_label} failed while downloading media: {err.reason}"
        ) from err


def build_fallback_plan(
    *,
    mode: str,
    theme: str,
    eras: list[str],
    style: str,
    anchor_label: str,
) -> dict[str, Any]:
    """Deterministic fallback plan used when --no-planner is set or the text planner fails."""
    subject = theme.strip() if theme.strip() else "this photographed scene"
    invariants = (
        "Exact same locked tripod camera position, focal length, horizon line, "
        "perspective geometry, and primary structural layout."
    )
    planned_eras: list[dict[str, str]] = []
    for idx, era in enumerate(eras):
        if mode == "theme" and idx == 0:
            prompt = (
                f"{subject} in {era}, {style}. Crisp architectural and environmental detail, "
                f"clear perspective and horizon line suitable as a fixed-camera temporal anchor, "
                f"no overlaid text, labels, frames, or watermarks."
            )
            caption = f"Baseline view of {subject} in {era}."
        else:
            prompt = (
                f"Keep the EXACT same fixed camera angle, lens framing, horizon line, perspective, "
                f"and core structural geometry from the reference image. Transform ONLY era-defining "
                f"details of {subject} to authentically depict {era}: period-accurate materials, "
                f"lighting, street/interior furnishings, clothing, vehicles, technology, and atmosphere. "
                f"Style: {style}. No overlaid text, borders, or watermarks."
            )
            caption = f"Same camera framing transformed to {era}."
        planned_eras.append(
            {
                "era": era,
                "title": era,
                "prompt": prompt,
                "caption": caption,
            }
        )

    return {
        "title": f"{subject} — Across Time" if theme.strip() else "Epoch Lens — Photo Across Time",
        "anchor_label": anchor_label,
        "camera_invariants": invariants,
        "eras": planned_eras,
        "planner_status": "fallback",
    }


def build_planner_payload(
    *,
    mode: str,
    theme: str,
    eras: list[str],
    auto_eras: bool,
    style: str,
    language: str | None,
    text_model: str,
    anchor_label: str,
    photo_data_uri: str | None = None,
) -> dict[str, Any]:
    """Build the POST /v1/chat/completions payload for planning eras and camera-locked prompts."""
    if auto_eras:
        era_rule = (
            "Choose 4 distinct, evocative chronological eras or parallel timelines that fit the scene best "
            "(for example spanning past, mid-century, present, and future)."
        )
    else:
        era_list_str = ", ".join(eras)
        era_rule = (
            f"Use these exact eras in this exact order ({len(eras)} items): [{era_list_str}]. "
            "Do not add, drop, or reorder eras."
        )

    if language:
        lang_rule = (
            f"Write 'title', 'anchor_label', 'camera_invariants', and each era's 'title' and 'caption' "
            f"naturally in {language}. Write every image 'prompt' in English for highest visual fidelity."
        )
    else:
        lang_rule = (
            "Write 'title', 'anchor_label', 'camera_invariants', and each era's 'title' and 'caption' "
            "in the same language as the user's theme (or English if none is given). "
            "Write every image 'prompt' in English for highest visual fidelity."
        )

    if mode == "photo":
        mode_rule = (
            "The user supplied a real anchor photo (attached if available). Every era entry will be generated "
            "as a chained image edit starting from this photo. Emphasize locking the exact camera position, "
            "framing, vanishing points, and major architectural/spatial anchors from the reference image while "
            "changing only period-specific surfaces, lighting, objects, attire, vehicles, and atmosphere."
        )
    else:
        mode_rule = (
            "Era 1 will be generated from scratch as the fixed-camera anchor image; Eras 2..N will be generated "
            "as chained image edits from the previous era image. Make Era 1's prompt establish a clear, memorable "
            "fixed-camera composition with strong geometric landmarks; make Eras 2..N prompts explicitly instruct "
            "preserving the exact same camera angle, horizon line, and structural layout while transforming only "
            "era-specific materials, objects, lighting, vehicles, clothing, and atmosphere."
        )

    system_prompt = (
        "You are a cinematographer and historical production designer planning a fixed-camera "
        "multi-era visual time-lapse called Epoch Lens.\n"
        f"{era_rule}\n"
        f"{mode_rule}\n"
        f"{lang_rule}\n"
        "Every image prompt MUST specify: no text overlays, no watermarks, no split-screens, no borders.\n"
        "Return ONLY a valid JSON object with these exact keys:\n"
        '  - "title": concise evocative title for the time-lapse\n'
        '  - "anchor_label": short label for the anchor photo (e.g., "Original Photo" or "2026 (Original)")\n'
        '  - "camera_invariants": 1-2 sentences describing the locked camera framing and fixed geometric anchors\n'
        '  - "eras": array of objects, each with:\n'
        '      - "era": short era identifier (e.g., "1920")\n'
        '      - "title": short display subtitle for the era\n'
        '      - "prompt": concrete English generation/edit prompt\n'
        '      - "caption": 1-2 vivid sentences explaining what changed physically in this era'
    )

    user_text = (
        f"Mode: {mode}\n"
        f"Scene/Theme: {theme or '(infer from attached photo)'}\n"
        f"Requested eras: {'auto (choose 4)' if auto_eras else ', '.join(eras)}\n"
        f"Visual style: {style}\n"
        f"Default anchor label: {anchor_label}"
    )
    if language:
        user_text += f"\nLanguage: {language}"

    if photo_data_uri:
        user_content: Any = [
            {"type": "text", "text": user_text},
            {"type": "image_url", "image_url": {"url": photo_data_uri}},
        ]
    else:
        user_content = user_text

    # Note: openai/gpt-5.4-nano does not support 'temperature' (verified in /models)
    return {
        "model": text_model,
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_content},
        ],
        "response_format": {"type": "json_object"},
    }


def parse_planner_response(
    raw_bytes: bytes,
    *,
    mode: str,
    theme: str,
    eras: list[str],
    auto_eras: bool,
    style: str,
    anchor_label: str,
) -> tuple[dict[str, Any], dict[str, int]]:
    """Parse Chat Completions JSON into a validated era plan, falling back cleanly on bad output."""
    fallback = build_fallback_plan(
        mode=mode, theme=theme, eras=eras, style=style, anchor_label=anchor_label
    )
    usage_counts = {"prompt_tokens": 0, "completion_tokens": 0}

    try:
        response = json.loads(raw_bytes.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        return fallback, usage_counts

    usage = response.get("usage")
    if isinstance(usage, dict):
        usage_counts["prompt_tokens"] = int(usage.get("prompt_tokens") or 0)
        usage_counts["completion_tokens"] = int(usage.get("completion_tokens") or 0)

    choices = response.get("choices")
    if not isinstance(choices, list) or not choices:
        return fallback, usage_counts

    message = choices[0].get("message") or {}
    content = message.get("content")
    if isinstance(content, list):
        content = "".join(part.get("text", "") for part in content if isinstance(part, dict))
    if not isinstance(content, str) or not content.strip():
        return fallback, usage_counts

    cleaned = content.strip()
    fence = re.match(r"^```(?:json)?\s*(.*?)\s*```$", cleaned, flags=re.DOTALL)
    if fence:
        cleaned = fence.group(1).strip()

    try:
        parsed = json.loads(cleaned)
    except json.JSONDecodeError:
        return fallback, usage_counts

    if not isinstance(parsed, dict) or not isinstance(parsed.get("eras"), list):
        return fallback, usage_counts

    raw_eras = parsed["eras"]
    if not auto_eras and len(raw_eras) != len(eras):
        return fallback, usage_counts
    if auto_eras and not (2 <= len(raw_eras) <= 8):
        return fallback, usage_counts

    validated_eras: list[dict[str, str]] = []
    for idx, item in enumerate(raw_eras):
        if not isinstance(item, dict):
            return fallback, usage_counts
        era_label = str(item.get("era") or (eras[idx] if idx < len(eras) else f"Era {idx + 1}")).strip()
        if not auto_eras:
            era_label = eras[idx]
        prompt = str(item.get("prompt") or "").strip()
        if not prompt:
            return fallback, usage_counts
        title = str(item.get("title") or era_label).strip()
        caption = str(item.get("caption") or f"Scene transformed to {era_label}.").strip()
        validated_eras.append(
            {
                "era": era_label,
                "title": title,
                "prompt": prompt,
                "caption": caption,
            }
        )

    return (
        {
            "title": str(parsed.get("title") or fallback["title"]).strip(),
            "anchor_label": str(parsed.get("anchor_label") or anchor_label).strip(),
            "camera_invariants": str(
                parsed.get("camera_invariants") or fallback["camera_invariants"]
            ).strip(),
            "eras": validated_eras,
            "planner_status": "model",
        },
        usage_counts,
    )


def build_image_gen_payload(
    *,
    prompt: str,
    model: str,
    size: str,
    image_format: str,
    seed: int | None = None,
) -> dict[str, Any]:
    """Build POST /v1/images/generations JSON body."""
    payload: dict[str, Any] = {
        "model": model,
        "prompt": prompt,
        "size": DEFAULT_SIZE if size == "auto" else size,
        "output_format": image_format,
        "response_format": "b64_json",
    }
    if seed is not None:
        payload["seed"] = seed
    return payload


def build_image_edit_payload(
    *,
    prompt: str,
    source_data_uri: str,
    model: str,
    size: str,
    image_format: str,
    seed: int | None = None,
) -> dict[str, Any]:
    """Build POST /v1/images/edits JSON body (OpenAI-compatible CreateImageEditRequest)."""
    payload: dict[str, Any] = {
        "model": model,
        "prompt": prompt,
        "image": [{"image_url": source_data_uri}],
        "size": size,
        "output_format": image_format,
        "response_format": "b64_json",
    }
    if seed is not None:
        payload["seed"] = seed
    return payload


def build_embedding_payload(
    *,
    image_data_uri: str,
    model: str,
    dimensions: int,
) -> dict[str, Any]:
    """Build POST /v1/embeddings JSON body for cohere/embed-v4.0 multimodal image embedding."""
    payload: dict[str, Any] = {
        "model": model,
        "input": {
            "type": "image_url",
            "image_url": {"url": image_data_uri},
        },
        "encoding_format": "float",
    }
    if "cohere" in model.lower():
        payload["input_type"] = "document"
        if dimensions in (256, 512, 1024, 1536):
            payload["dimensions"] = dimensions
    elif dimensions:
        payload["dimensions"] = dimensions
    return payload


def extract_image_bytes(
    raw_bytes: bytes,
    default_ext: str,
    timeout: int,
) -> tuple[bytes, str]:
    """Decode base64 image data (or fetch returned URL) from Pollinations image endpoints."""
    try:
        response = json.loads(raw_bytes.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as err:
        raise EpochLensError(f"Image endpoint returned non-JSON response: {err}") from err

    items = response.get("data")
    if not isinstance(items, list) or not items or not isinstance(items[0], dict):
        raise EpochLensError("Image endpoint response contained no image data.")

    item = items[0]
    media_type = str(item.get("media_type") or "").split(";")[0].strip().lower()
    ext = MEDIA_TYPE_TO_EXT.get(media_type, default_ext)

    if item.get("b64_json"):
        try:
            decoded = base64.b64decode(item["b64_json"])
            detected_mt = detect_media_type(Path(f"img.{ext}"), decoded)
            ext = MEDIA_TYPE_TO_EXT.get(detected_mt, ext)
            return decoded, ext
        except Exception as err:
            raise EpochLensError(f"Failed to decode base64 image data: {err}") from err

    if item.get("url"):
        downloaded, dl_content_type = http_get_bytes(
            str(item["url"]), timeout, "Image download"
        )
        ext = MEDIA_TYPE_TO_EXT.get(dl_content_type, ext)
        return downloaded, ext

    raise EpochLensError("Image endpoint returned neither 'b64_json' nor 'url'.")


def extract_embedding_vector(raw_bytes: bytes) -> tuple[list[float], int]:
    """Parse OpenAI-compatible CreateEmbeddingResponse into (float_vector, prompt_tokens)."""
    try:
        response = json.loads(raw_bytes.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as err:
        raise EpochLensError(f"Embedding endpoint returned non-JSON response: {err}") from err

    items = response.get("data")
    if not isinstance(items, list) or not items or not isinstance(items[0], dict):
        raise EpochLensError("Embedding endpoint response contained no embedding vector.")

    raw_vec = items[0].get("embedding")
    vector: list[float]
    if isinstance(raw_vec, list) and raw_vec:
        vector = [float(v) for v in raw_vec]
    elif isinstance(raw_vec, str) and raw_vec:
        buf = base64.b64decode(raw_vec)
        count = len(buf) // 4
        if count == 0 or len(buf) % 4 != 0:
            raise EpochLensError("Embedding endpoint returned malformed base64 float32 vector.")
        vector = list(struct.unpack(f"<{count}f", buf))
    else:
        raise EpochLensError("Embedding endpoint returned an empty or unsupported vector format.")

    usage = response.get("usage") or {}
    prompt_tokens = int(usage.get("prompt_tokens") or usage.get("total_tokens") or 0)
    return vector, prompt_tokens


def cosine_similarity(vec_a: list[float], vec_b: list[float]) -> float:
    """Compute cosine similarity between two equal-length float vectors."""
    if not vec_a or len(vec_a) != len(vec_b):
        raise EpochLensError(
            f"Cannot compute cosine similarity on mismatched vector lengths ({len(vec_a)} vs {len(vec_b)})."
        )
    dot = sum(a * b for a, b in zip(vec_a, vec_b))
    norm_a = math.sqrt(sum(a * a for a in vec_a))
    norm_b = math.sqrt(sum(b * b for b in vec_b))
    if norm_a == 0.0 or norm_b == 0.0:
        return 0.0
    return max(-1.0, min(1.0, dot / (norm_a * norm_b)))


def reinforce_camera_lock_prompt(
    base_prompt: str,
    camera_invariants: str,
    *,
    reanchored: bool,
) -> str:
    """Build a stronger framing-preservation edit prompt used on similarity retry."""
    anchor_note = (
        "CRITICAL RE-ALIGNMENT: Stay strictly locked to this anchor image's exact camera viewpoint, "
        "horizon height, vanishing points, and primary architecture/foreground placement. "
        if reanchored
        else "CRITICAL CAMERA LOCK: Preserve the exact pixel layout, camera viewpoint, horizon line, "
        "and primary structural edges of the input image without zooming, panning, cropping, or rotating. "
    )
    return (
        f"{anchor_note}"
        f"Locked invariants: {camera_invariants} "
        f"Apply only era-specific visual styling, materials, objects, and lighting: {base_prompt}"
    )


def estimate_run_cost(
    *,
    text_model: str,
    image_model: str,
    edit_model: str,
    embed_model: str,
    planner_calls: int,
    planner_prompt_tokens: int,
    planner_completion_tokens: int,
    gen_calls: int,
    edit_calls: int,
    embed_calls: int,
    embed_prompt_tokens: int,
) -> dict[str, Any]:
    """Calculate itemized and total estimated Pollen cost using verified catalog prices."""
    items: list[dict[str, Any]] = []
    total = 0.0

    # 1. Text planner
    if planner_calls > 0:
        t_price = CATALOG_PRICING.get(text_model)
        if t_price:
            p_tok = planner_prompt_tokens or 800 * planner_calls
            c_tok = planner_completion_tokens or 900 * planner_calls
            cost = p_tok * t_price["prompt_text_token"] + c_tok * t_price["completion_text_token"]
            total += cost
            items.append(
                {
                    "step": "Era planning",
                    "model": text_model,
                    "calls": planner_calls,
                    "detail": f"{p_tok} prompt + {c_tok} completion tokens"
                    + ("" if planner_prompt_tokens else " (est.)"),
                    "pollen": round(cost, 6),
                }
            )
        else:
            items.append(
                {
                    "step": "Era planning",
                    "model": text_model,
                    "calls": planner_calls,
                    "detail": "custom model (check /models pricing)",
                    "pollen": None,
                }
            )

    # 2. Anchor image generation (theme mode)
    if gen_calls > 0:
        g_price = CATALOG_PRICING.get(image_model)
        if g_price and "flat_image" in g_price:
            cost = gen_calls * g_price["flat_image"]
            total += cost
            items.append(
                {
                    "step": "Anchor image generation",
                    "model": image_model,
                    "calls": gen_calls,
                    "detail": f"{gen_calls} × {g_price['flat_image']:.4f} Pollen/image",
                    "pollen": round(cost, 6),
                }
            )
        else:
            items.append(
                {
                    "step": "Anchor image generation",
                    "model": image_model,
                    "calls": gen_calls,
                    "detail": "custom model (check /models pricing)",
                    "pollen": None,
                }
            )

    # 3. Chained image edits (including retries)
    if edit_calls > 0:
        e_price = CATALOG_PRICING.get(edit_model)
        if e_price and "flat_image" in e_price:
            cost = edit_calls * e_price["flat_image"]
            total += cost
            items.append(
                {
                    "step": "Chained era image edits",
                    "model": edit_model,
                    "calls": edit_calls,
                    "detail": f"{edit_calls} × {e_price['flat_image']:.4f} Pollen/image",
                    "pollen": round(cost, 6),
                }
            )
        else:
            items.append(
                {
                    "step": "Chained era image edits",
                    "model": edit_model,
                    "calls": edit_calls,
                    "detail": "custom model (check /models pricing)",
                    "pollen": None,
                }
            )

    # 4. Vector embeddings
    if embed_calls > 0:
        v_price = CATALOG_PRICING.get(embed_model)
        if v_price and "prompt_image_token" in v_price:
            tokens = embed_prompt_tokens or int(embed_calls * v_price.get("est_image_tokens", 1600.0))
            cost = tokens * v_price["prompt_image_token"]
            total += cost
            items.append(
                {
                    "step": "Vector similarity verification",
                    "model": embed_model,
                    "calls": embed_calls,
                    "detail": f"{tokens} image tokens" + ("" if embed_prompt_tokens else " (est.)"),
                    "pollen": round(cost, 6),
                }
            )
        else:
            items.append(
                {
                    "step": "Vector similarity verification",
                    "model": embed_model,
                    "calls": embed_calls,
                    "detail": "custom model (check /models pricing)",
                    "pollen": None,
                }
            )

    return {
        "currency": "pollen",
        "items": items,
        "total_estimated_pollen": round(total, 6),
    }


def safe_json_for_script(obj: Any) -> str:
    """Serialize JSON safely for inline <script> embedding without XSS breakout."""
    raw = json.dumps(obj, ensure_ascii=False)
    return (
        raw.replace("&", "\\u0026")
        .replace("<", "\\u003c")
        .replace(">", "\\u003e")
        .replace("\u2028", "\\u2028")
        .replace("\u2029", "\\u2029")
    )


def render_html_viewer(
    manifest: dict[str, Any],
    output_dir: Path,
    *,
    embed_mode: str = "base64",
) -> str:
    """Render a self-contained offline HTML curtain & timeline comparison page with CSP and escaping."""
    title = str(manifest.get("title") or "Epoch Lens")
    mode = str(manifest.get("mode") or "theme")
    theme = str(manifest.get("theme") or "")
    camera_invariants = str(manifest.get("camera_invariants") or "")
    thresholds = manifest.get("thresholds") or {}
    min_sim_prev = thresholds.get("min_sim_prev", DEFAULT_MIN_SIM_PREV)
    min_sim_anchor = thresholds.get("min_sim_anchor", DEFAULT_MIN_SIM_ANCHOR)
    models = manifest.get("models") or {}
    cost = manifest.get("cost_estimate") or {}
    frames = manifest.get("frames") or []

    js_frames: list[dict[str, Any]] = []
    card_blocks: list[str] = []
    any_low_sim = False

    for idx, frame in enumerate(frames):
        raw_filename = str(frame.get("filename") or "")
        filename = Path(raw_filename).name
        if not filename or filename != raw_filename:
            raise EpochLensError(f"Invalid frame filename in manifest: {raw_filename!r}")
        img_path = output_dir / filename
        if embed_mode == "base64":
            raw = img_path.read_bytes()
            media_type = detect_media_type(img_path, raw)
            src = bytes_to_data_uri(raw, media_type)
        else:
            src = f"./{filename}"

        status = str(frame.get("status") or "anchor")
        if status == "low_similarity":
            any_low_sim = True

        sim_prev = frame.get("sim_prev")
        sim_anchor = frame.get("sim_anchor")
        retried = bool(frame.get("retried"))

        js_frames.append(
            {
                "index": idx,
                "era": str(frame.get("era") or f"Frame {idx + 1}"),
                "title": str(frame.get("title") or frame.get("era") or f"Frame {idx + 1}"),
                "caption": str(frame.get("caption") or ""),
                "prompt": str(frame.get("prompt") or ""),
                "filename": filename,
                "src": src,
                "status": status,
                "sim_prev": sim_prev,
                "sim_anchor": sim_anchor,
                "retried": retried,
            }
        )

        badge_cls = {
            "anchor": "badge-anchor",
            "pass": "badge-pass",
            "pass_after_retry": "badge-retry-pass",
            "low_similarity": "badge-warn",
            "unverified": "badge-muted",
        }.get(status, "badge-muted")

        badge_label = {
            "anchor": "ANCHOR",
            "pass": "VERIFIED",
            "pass_after_retry": "VERIFIED (AFTER RETRY)",
            "low_similarity": "LOW SIMILARITY",
            "unverified": "UNVERIFIED",
        }.get(status, status.upper())

        sim_bits = []
        if sim_prev is not None:
            sim_bits.append(f"prev: {sim_prev:.3f}")
        if sim_anchor is not None:
            sim_bits.append(f"anchor: {sim_anchor:.3f}")
        sim_text = " · ".join(sim_bits) if sim_bits else "reference frame"

        prompt_html = ""
        if frame.get("prompt"):
            prompt_html = (
                "<details class='prompt-box'>"
                "<summary>Edit / generation prompt</summary>"
                f"<p>{html.escape(str(frame['prompt']), quote=True)}</p>"
                "</details>"
            )

        card_blocks.append(
            "<article class='era-card'>"
            "<div class='era-card-head'>"
            f"<div><span class='era-pill'>{html.escape(str(frame.get('era') or ''), quote=True)}</span> "
            f"<strong>{html.escape(str(frame.get('title') or ''), quote=True)}</strong></div>"
            f"<span class='badge {badge_cls}'>{html.escape(badge_label, quote=True)}</span>"
            "</div>"
            f"<p class='era-caption'>{html.escape(str(frame.get('caption') or ''), quote=True)}</p>"
            f"<div class='era-metrics'>Vector cosine ({html.escape(str(models.get('embed') or DEFAULT_EMBED_MODEL), quote=True)}): "
            f"<code>{html.escape(sim_text, quote=True)}</code>"
            + (" · <em>retried once</em>" if retried else "")
            + "</div>"
            f"{prompt_html}"
            "</article>"
        )

    esc_title = html.escape(title, quote=True)
    esc_theme = html.escape(theme, quote=True)
    esc_invariants = html.escape(camera_invariants, quote=True)
    esc_mode = html.escape(mode, quote=True)
    esc_total_pollen = html.escape(f"{cost.get('total_estimated_pollen', 0.0):.5f}", quote=True)
    frames_json = safe_json_for_script(js_frames)

    warning_banner = ""
    if any_low_sim:
        warning_banner = (
            "<div class='warn-banner' role='alert'>"
            "<strong>Camera drift notice:</strong> One or more eras remained below the vector similarity "
            f"threshold (<code>sim_prev &ge; {min_sim_prev:.2f}</code>, <code>sim_anchor &ge; {min_sim_anchor:.2f}</code>) "
            "even after an automatic retry. Those frames are honestly marked <strong>LOW SIMILARITY</strong> below."
            "</div>"
        )

    return f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <meta http-equiv="Content-Security-Policy" content="default-src 'none'; img-src 'self' data:; style-src 'unsafe-inline'; script-src 'unsafe-inline';">
  <title>{esc_title} — Epoch Lens</title>
  <style>
    :root {{
      --bg: #0e1015;
      --panel: #161a23;
      --panel-2: #1d2230;
      --border: #2a3144;
      --text: #eef1f7;
      --muted: #98a3b8;
      --accent: #f5b942;
      --accent-2: #6ad3ff;
      --pass: #47d18c;
      --warn: #ff7a59;
      --radius: 14px;
    }}
    * {{ box-sizing: border-box; }}
    body {{
      margin: 0;
      font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, Helvetica, Arial, sans-serif;
      background: radial-gradient(circle at top, #171c28 0%, var(--bg) 60%);
      color: var(--text);
      line-height: 1.55;
    }}
    .wrap {{
      max-width: 1120px;
      margin: 0 auto;
      padding: 28px 18px 64px;
    }}
    header {{
      display: flex;
      flex-wrap: wrap;
      justify-content: space-between;
      align-items: flex-end;
      gap: 16px;
      margin-bottom: 20px;
    }}
    h1 {{
      margin: 0 0 6px;
      font-size: clamp(1.5rem, 3vw, 2.15rem);
      letter-spacing: -0.02em;
    }}
    .sub {{
      margin: 0;
      color: var(--muted);
      font-size: 0.95rem;
    }}
    .meta-pills {{
      display: flex;
      flex-wrap: wrap;
      gap: 8px;
    }}
    .meta-pill {{
      background: var(--panel-2);
      border: 1px solid var(--border);
      border-radius: 999px;
      padding: 5px 12px;
      font-size: 0.8rem;
      color: var(--muted);
    }}
    .warn-banner {{
      background: rgba(255, 122, 89, 0.14);
      border: 1px solid rgba(255, 122, 89, 0.48);
      color: #ffd7cc;
      border-radius: var(--radius);
      padding: 12px 16px;
      margin-bottom: 18px;
      font-size: 0.92rem;
    }}
    .viewer-shell {{
      background: var(--panel);
      border: 1px solid var(--border);
      border-radius: var(--radius);
      padding: 16px;
      box-shadow: 0 22px 50px rgba(0, 0, 0, 0.45);
    }}
    .toolbar {{
      display: flex;
      flex-wrap: wrap;
      justify-content: space-between;
      align-items: center;
      gap: 12px;
      margin-bottom: 14px;
    }}
    .mode-tabs {{
      display: inline-flex;
      background: var(--panel-2);
      border: 1px solid var(--border);
      border-radius: 10px;
      padding: 4px;
      gap: 4px;
    }}
    .mode-btn {{
      border: 0;
      background: transparent;
      color: var(--muted);
      padding: 7px 14px;
      border-radius: 7px;
      font-size: 0.88rem;
      font-weight: 600;
      cursor: pointer;
    }}
    .mode-btn.active {{
      background: var(--accent);
      color: #16140d;
    }}
    .pair-controls {{
      display: flex;
      flex-wrap: wrap;
      align-items: center;
      gap: 10px;
      font-size: 0.86rem;
      color: var(--muted);
    }}
    .pair-controls select {{
      background: var(--panel-2);
      color: var(--text);
      border: 1px solid var(--border);
      border-radius: 8px;
      padding: 6px 10px;
      font-size: 0.88rem;
    }}
    .stage {{
      position: relative;
      width: 100%;
      aspect-ratio: 4 / 3;
      background: #080a0f;
      border-radius: 10px;
      overflow: hidden;
      user-select: none;
      touch-action: none;
      cursor: ew-resize;
    }}
    .stage img {{
      position: absolute;
      inset: 0;
      width: 100%;
      height: 100%;
      object-fit: cover;
      pointer-events: none;
      display: block;
    }}
    #img-left-wrap {{
      position: absolute;
      inset: 0;
      overflow: hidden;
      clip-path: inset(0 50% 0 0);
    }}
    #curtain-line {{
      position: absolute;
      top: 0;
      bottom: 0;
      left: 50%;
      width: 2px;
      background: rgba(255, 255, 255, 0.92);
      box-shadow: 0 0 12px rgba(0, 0, 0, 0.8);
      transform: translateX(-1px);
      pointer-events: none;
    }}
    #curtain-knob {{
      position: absolute;
      top: 50%;
      left: 50%;
      transform: translate(-50%, -50%);
      width: 42px;
      height: 42px;
      border-radius: 50%;
      background: var(--accent);
      color: #14120c;
      font-weight: 800;
      font-size: 16px;
      display: flex;
      align-items: center;
      justify-content: center;
      box-shadow: 0 4px 18px rgba(0, 0, 0, 0.55);
      border: 2px solid #fff;
      pointer-events: none;
    }}
    .tag-overlay {{
      position: absolute;
      top: 14px;
      padding: 6px 12px;
      border-radius: 999px;
      background: rgba(10, 12, 18, 0.78);
      border: 1px solid rgba(255, 255, 255, 0.18);
      font-size: 0.82rem;
      font-weight: 600;
      backdrop-filter: blur(6px);
      pointer-events: none;
    }}
    .tag-left {{ left: 14px; color: var(--accent); }}
    .tag-right {{ right: 14px; color: var(--accent-2); }}
    .slider-row {{
      display: flex;
      align-items: center;
      gap: 12px;
      margin-top: 14px;
    }}
    .slider-row input[type="range"] {{
      flex: 1;
      accent-color: var(--accent);
      cursor: pointer;
    }}
    .play-btn {{
      border: 1px solid var(--border);
      background: var(--panel-2);
      color: var(--text);
      padding: 6px 12px;
      border-radius: 8px;
      font-size: 0.84rem;
      cursor: pointer;
    }}
    .play-btn:hover {{ border-color: var(--accent); }}
    .hidden {{ display: none !important; }}
    .invariants {{
      margin-top: 16px;
      padding: 12px 14px;
      border-radius: 10px;
      background: var(--panel-2);
      border: 1px solid var(--border);
      font-size: 0.88rem;
      color: var(--muted);
    }}
    .invariants strong {{ color: var(--text); }}
    .era-grid {{
      display: grid;
      grid-template-columns: repeat(auto-fit, minmax(260px, 1fr));
      gap: 14px;
      margin-top: 22px;
    }}
    .era-card {{
      background: var(--panel);
      border: 1px solid var(--border);
      border-radius: var(--radius);
      padding: 14px 16px;
    }}
    .era-card-head {{
      display: flex;
      justify-content: space-between;
      align-items: center;
      gap: 8px;
      margin-bottom: 8px;
    }}
    .era-pill {{
      display: inline-block;
      background: var(--panel-2);
      border: 1px solid var(--border);
      color: var(--accent);
      font-weight: 700;
      font-size: 0.78rem;
      padding: 2px 8px;
      border-radius: 999px;
      margin-right: 4px;
    }}
    .badge {{
      font-size: 0.7rem;
      font-weight: 700;
      padding: 3px 8px;
      border-radius: 999px;
      letter-spacing: 0.03em;
      white-space: nowrap;
    }}
    .badge-anchor {{ background: rgba(106, 211, 255, 0.16); color: var(--accent-2); }}
    .badge-pass {{ background: rgba(71, 209, 140, 0.16); color: var(--pass); }}
    .badge-retry-pass {{ background: rgba(245, 185, 66, 0.18); color: var(--accent); }}
    .badge-warn {{ background: rgba(255, 122, 89, 0.22); color: var(--warn); }}
    .badge-muted {{ background: rgba(152, 163, 184, 0.16); color: var(--muted); }}
    .era-caption {{
      margin: 0 0 10px;
      font-size: 0.9rem;
      color: #d7deec;
    }}
    .era-metrics {{
      font-size: 0.8rem;
      color: var(--muted);
    }}
    .prompt-box {{
      margin-top: 10px;
      font-size: 0.8rem;
      color: var(--muted);
    }}
    .prompt-box summary {{
      cursor: pointer;
      color: var(--accent-2);
    }}
    .prompt-box p {{
      margin: 8px 0 0;
      padding: 8px 10px;
      background: var(--panel-2);
      border-radius: 8px;
      color: #cfd7e6;
      word-break: break-word;
    }}
    footer {{
      margin-top: 28px;
      text-align: center;
      color: var(--muted);
      font-size: 0.82rem;
    }}
  </style>
</head>
<body>
  <main class="wrap">
    <header>
      <div>
        <h1>{esc_title}</h1>
        <p class="sub">{esc_theme if esc_theme else "Fixed-camera multi-era visual time-lapse"}</p>
      </div>
      <div class="meta-pills">
        <span class="meta-pill">Mode: {esc_mode}</span>
        <span class="meta-pill">Frames: {len(frames)}</span>
        <span class="meta-pill">Est. cost: {esc_total_pollen} Pollen</span>
      </div>
    </header>

    {warning_banner}

    <section class="viewer-shell" aria-label="Interactive multi-era comparison">
      <div class="toolbar">
        <div class="mode-tabs" role="tablist">
          <button id="tab-curtain" class="mode-btn active" type="button" role="tab" aria-selected="true">Curtain Compare</button>
          <button id="tab-timeline" class="mode-btn" type="button" role="tab" aria-selected="false">Timeline Crossfade</button>
        </div>

        <div id="pair-controls" class="pair-controls">
          <label for="select-left">Left</label>
          <select id="select-left" aria-label="Left era"></select>
          <span>vs</span>
          <label for="select-right">Right</label>
          <select id="select-right" aria-label="Right era"></select>
        </div>
      </div>

      <div id="stage" class="stage" tabindex="0" aria-label="Drag left or right to compare eras">
        <img id="img-right" alt="">
        <div id="img-left-wrap">
          <img id="img-left" alt="">
        </div>
        <div id="curtain-line"></div>
        <div id="curtain-knob" aria-hidden="true">&#8596;</div>
        <span id="tag-left" class="tag-overlay tag-left"></span>
        <span id="tag-right" class="tag-overlay tag-right"></span>
      </div>

      <div id="curtain-bar" class="slider-row">
        <span class="sub">Split</span>
        <input id="curtain-range" type="range" min="0" max="100" value="50" aria-label="Curtain split percentage">
        <span id="curtain-pct" class="sub">50%</span>
      </div>

      <div id="timeline-bar" class="slider-row hidden">
        <button id="play-toggle" class="play-btn" type="button">Play</button>
        <input id="timeline-range" type="range" min="0" max="100" value="0" step="0.5" aria-label="Timeline scrubber">
        <span id="timeline-readout" class="sub"></span>
      </div>

      <div class="invariants">
        <strong>Locked camera invariants:</strong> {esc_invariants}
      </div>
    </section>

    <section class="era-grid" aria-label="Era details and vector verification">
      {"".join(card_blocks)}
    </section>

    <footer>
      Generated offline by <strong>epoch-lens</strong> using Pollinations
      (<code>{html.escape(str(models.get("edit") or DEFAULT_EDIT_MODEL), quote=True)}</code> +
      <code>{html.escape(str(models.get("embed") or DEFAULT_EMBED_MODEL), quote=True)}</code>).
      Thresholds: <code>sim_prev &ge; {min_sim_prev:.2f}</code>, <code>sim_anchor &ge; {min_sim_anchor:.2f}</code>.
    </footer>
  </main>

  <script>
  (() => {{
    const FRAMES = {frames_json};
    if (!FRAMES.length) return;

    const stage = document.getElementById("stage");
    const imgLeft = document.getElementById("img-left");
    const imgRight = document.getElementById("img-right");
    const imgLeftWrap = document.getElementById("img-left-wrap");
    const curtainLine = document.getElementById("curtain-line");
    const curtainKnob = document.getElementById("curtain-knob");
    const tagLeft = document.getElementById("tag-left");
    const tagRight = document.getElementById("tag-right");
    const selectLeft = document.getElementById("select-left");
    const selectRight = document.getElementById("select-right");
    const curtainRange = document.getElementById("curtain-range");
    const curtainPct = document.getElementById("curtain-pct");
    const timelineRange = document.getElementById("timeline-range");
    const timelineReadout = document.getElementById("timeline-readout");
    const tabCurtain = document.getElementById("tab-curtain");
    const tabTimeline = document.getElementById("tab-timeline");
    const pairControls = document.getElementById("pair-controls");
    const curtainBar = document.getElementById("curtain-bar");
    const timelineBar = document.getElementById("timeline-bar");
    const playToggle = document.getElementById("play-toggle");

    let mode = "curtain";
    let split = 50;
    let leftIdx = 0;
    let rightIdx = FRAMES.length - 1;
    let dragging = false;
    let playing = false;
    let rafId = null;

    FRAMES.forEach((f, idx) => {{
      const optL = document.createElement("option");
      optL.value = String(idx);
      optL.textContent = f.era + (f.title && f.title !== f.era ? " — " + f.title : "");
      selectLeft.appendChild(optL);

      const optR = document.createElement("option");
      optR.value = String(idx);
      optR.textContent = optL.textContent;
      selectRight.appendChild(optR);
    }});

    selectLeft.value = String(leftIdx);
    selectRight.value = String(rightIdx);

    function syncAspect() {{
      if (imgRight.naturalWidth && imgRight.naturalHeight) {{
        stage.style.aspectRatio = imgRight.naturalWidth + " / " + imgRight.naturalHeight;
      }}
    }}
    imgRight.addEventListener("load", syncAspect);

    function applyCurtain() {{
      const lf = FRAMES[leftIdx];
      const rf = FRAMES[rightIdx];
      imgLeft.src = lf.src;
      imgLeft.alt = lf.era + ": " + lf.caption;
      imgRight.src = rf.src;
      imgRight.alt = rf.era + ": " + rf.caption;
      imgLeftWrap.style.opacity = "1";
      imgLeftWrap.style.clipPath = "inset(0 " + (100 - split) + "% 0 0)";
      curtainLine.style.left = split + "%";
      curtainKnob.style.left = split + "%";
      curtainLine.classList.remove("hidden");
      curtainKnob.classList.remove("hidden");
      tagLeft.textContent = lf.era;
      tagRight.textContent = rf.era;
      tagRight.classList.remove("hidden");
      curtainRange.value = String(Math.round(split));
      curtainPct.textContent = Math.round(split) + "%";
    }}

    function applyTimeline() {{
      const maxPos = Math.max(1, FRAMES.length - 1);
      const pos = (parseFloat(timelineRange.value) / 100) * maxPos;
      const i0 = Math.min(FRAMES.length - 1, Math.floor(pos));
      const i1 = Math.min(FRAMES.length - 1, i0 + 1);
      const frac = pos - i0;
      const f0 = FRAMES[i0];
      const f1 = FRAMES[i1];

      imgRight.src = f1.src;
      imgRight.alt = f1.era;
      imgLeft.src = f0.src;
      imgLeft.alt = f0.era;
      imgLeftWrap.style.clipPath = "none";
      imgLeftWrap.style.opacity = String(1 - frac);
      curtainLine.classList.add("hidden");
      curtainKnob.classList.add("hidden");
      tagLeft.textContent = frac < 0.5 ? f0.era : f1.era;
      tagRight.classList.add("hidden");
      timelineReadout.textContent = f0.era === f1.era ? f0.era : (f0.era + " \u2192 " + f1.era);
    }}

    function setMode(nextMode) {{
      mode = nextMode;
      if (playing) togglePlay();
      const isCurtain = mode === "curtain";
      tabCurtain.classList.toggle("active", isCurtain);
      tabTimeline.classList.toggle("active", !isCurtain);
      tabCurtain.setAttribute("aria-selected", String(isCurtain));
      tabTimeline.setAttribute("aria-selected", String(!isCurtain));
      pairControls.classList.toggle("hidden", !isCurtain);
      curtainBar.classList.toggle("hidden", !isCurtain);
      timelineBar.classList.toggle("hidden", isCurtain);
      stage.style.cursor = isCurtain ? "ew-resize" : "default";
      if (isCurtain) applyCurtain();
      else applyTimeline();
    }}

    function updateSplitFromClientX(clientX) {{
      const rect = stage.getBoundingClientRect();
      if (!rect.width) return;
      split = Math.max(0, Math.min(100, ((clientX - rect.left) / rect.width) * 100));
      applyCurtain();
    }}

    stage.addEventListener("pointerdown", (e) => {{
      if (mode !== "curtain") return;
      dragging = true;
      stage.setPointerCapture(e.pointerId);
      updateSplitFromClientX(e.clientX);
    }});
    stage.addEventListener("pointermove", (e) => {{
      if (!dragging || mode !== "curtain") return;
      updateSplitFromClientX(e.clientX);
    }});
    stage.addEventListener("pointerup", () => {{ dragging = false; }});
    stage.addEventListener("pointercancel", () => {{ dragging = false; }});
    stage.addEventListener("keydown", (e) => {{
      if (mode !== "curtain") return;
      if (e.key === "ArrowLeft") {{ split = Math.max(0, split - 3); applyCurtain(); }}
      if (e.key === "ArrowRight") {{ split = Math.min(100, split + 3); applyCurtain(); }}
    }});

    curtainRange.addEventListener("input", () => {{
      split = parseFloat(curtainRange.value);
      applyCurtain();
    }});
    selectLeft.addEventListener("change", () => {{
      leftIdx = parseInt(selectLeft.value, 10);
      applyCurtain();
    }});
    selectRight.addEventListener("change", () => {{
      rightIdx = parseInt(selectRight.value, 10);
      applyCurtain();
    }});
    timelineRange.addEventListener("input", applyTimeline);
    tabCurtain.addEventListener("click", () => setMode("curtain"));
    tabTimeline.addEventListener("click", () => setMode("timeline"));

    function stepPlayback() {{
      if (!playing) return;
      let val = parseFloat(timelineRange.value) + 0.35;
      if (val > 100) val = 0;
      timelineRange.value = val.toFixed(2);
      applyTimeline();
      rafId = requestAnimationFrame(stepPlayback);
    }}
    function togglePlay() {{
      playing = !playing;
      playToggle.textContent = playing ? "Pause" : "Play";
      if (playing) rafId = requestAnimationFrame(stepPlayback);
      else if (rafId !== null) cancelAnimationFrame(rafId);
    }}
    playToggle.addEventListener("click", togglePlay);

    applyCurtain();
  }})();
  </script>
</body>
</html>
"""


def render_report_markdown(manifest: dict[str, Any]) -> str:
    """Render the human-readable report.md summarizing eras, prompts, similarity scores, and costs."""
    title = str(manifest.get("title") or "Epoch Lens")
    created_at = str(manifest.get("created_at") or dt.date.today().isoformat())
    mode = str(manifest.get("mode") or "theme")
    theme = str(manifest.get("theme") or "(photo input)")
    invariants = str(manifest.get("camera_invariants") or "")
    models = manifest.get("models") or {}
    thresholds = manifest.get("thresholds") or {}
    frames = manifest.get("frames") or []
    cost = manifest.get("cost_estimate") or {}

    lines = [
        f"# {title}",
        "",
        f"- **Generated:** {created_at}",
        f"- **Mode:** `{mode}`",
        f"- **Scene / Theme:** {theme}",
        f"- **Planner status:** `{manifest.get('planner_status', 'unknown')}`",
        f"- **Interactive viewer:** [`epoch-lens.html`](./epoch-lens.html) (offline-ready curtain & timeline comparison)",
        f"- **Verification thresholds:** `sim_prev >= {thresholds.get('min_sim_prev', DEFAULT_MIN_SIM_PREV):.2f}`, "
        f"`sim_anchor >= {thresholds.get('min_sim_anchor', DEFAULT_MIN_SIM_ANCHOR):.2f}`",
        "",
        "## Locked Camera Invariants",
        "",
        f"> {invariants}",
        "",
        "## Era Sequence & Vector Similarity Verification",
        "",
        "| # | Era | Image | Sim vs Prev | Sim vs Anchor | Retried | Status |",
        "| --- | --- | --- | --- | --- | --- | --- |",
    ]

    for idx, f in enumerate(frames, start=1):
        sim_p = f"{f['sim_prev']:.4f}" if f.get("sim_prev") is not None else "—"
        sim_a = f"{f['sim_anchor']:.4f}" if f.get("sim_anchor") is not None else "—"
        retried = "Yes (1)" if f.get("retried") else "No"
        status = str(f.get("status") or "anchor")
        lines.append(
            f"| {idx} | {f.get('era', '')} | [`{f.get('filename', '')}`](./{f.get('filename', '')}) "
            f"| `{sim_p}` | `{sim_a}` | {retried} | `{status}` |"
        )

    lines.extend(["", "## Era Notes & Prompts", ""])
    for idx, f in enumerate(frames, start=1):
        lines.append(f"### {idx}. {f.get('era', '')} — {f.get('title', '')}")
        lines.append("")
        lines.append(f"![{str(f.get('era', '')).replace(']', '')}](./{f.get('filename', '')})")
        lines.append("")
        if f.get("caption"):
            lines.append(f"{f['caption']}")
            lines.append("")
        if f.get("prompt"):
            lines.append(f"- **Prompt:** {f['prompt']}")
        if f.get("status") == "low_similarity":
            lines.append(
                "- **Verification warning:** Cosine similarity stayed below threshold even after "
                "automatic retry. Inspect visually or re-run with a different seed/model."
            )
        attempts = f.get("attempts") or []
        if len(attempts) > 1:
            summary_bits = [
                f"attempt {a['attempt']}: sim_prev={a['sim_prev']:.4f}, sim_anchor={a['sim_anchor']:.4f}"
                for a in attempts
            ]
            lines.append(f"- **Retry log:** {'; '.join(summary_bits)}")
        lines.append("")

    lines.extend(
        [
            "## Models & Estimated Pollen Cost",
            "",
            "| Step | Model | Calls | Usage / Rate | Est. Pollen |",
            "| --- | --- | ---: | --- | ---: |",
        ]
    )
    for item in cost.get("items") or []:
        p_str = f"{item['pollen']:.6f}" if item.get("pollen") is not None else "n/a"
        lines.append(
            f"| {item['step']} | `{item['model']}` | {item['calls']} | {item['detail']} | `{p_str}` |"
        )
    lines.append(
        f"| **Total** | | | | **`{cost.get('total_estimated_pollen', 0.0):.6f}`** |"
    )
    lines.append("")
    lines.append(
        f"*Models configured: text=`{models.get('text')}`, image=`{models.get('image')}`, "
        f"edit=`{models.get('edit')}`, embed=`{models.get('embed')}`.*"
    )
    lines.append("")
    return "\n".join(lines)


def write_bundle_outputs(
    manifest: dict[str, Any],
    output_dir: Path,
    *,
    embed_mode: str = "base64",
) -> tuple[Path, Path, Path]:
    """Write verification.json, report.md, and epoch-lens.html into output_dir."""
    output_dir.mkdir(parents=True, exist_ok=True)
    verification_path = output_dir / "verification.json"
    report_path = output_dir / "report.md"
    html_path = output_dir / "epoch-lens.html"

    verification_path.write_text(
        json.dumps(manifest, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    report_path.write_text(render_report_markdown(manifest), encoding="utf-8")
    html_path.write_text(
        render_html_viewer(manifest, output_dir, embed_mode=embed_mode), encoding="utf-8"
    )
    return html_path, report_path, verification_path


def print_dry_run(
    args: argparse.Namespace,
    *,
    mode: str,
    eras: list[str],
    auto_eras: bool,
    output_dir: Path,
    effective_size: str,
) -> None:
    """Print every planned HTTP request (method, URL, model, key parameters) without API calls."""
    _, auth_source = resolve_auth()
    if auth_source == AUTH_SOURCE_POLLI:
        auth_header = "Bearer <redacted:polli>"
    elif auth_source == AUTH_SOURCE_ENV:
        auth_header = "Bearer <redacted:env>"
    else:
        auth_header = "Bearer <none — sign in with 'polli auth login' for live runs>"

    headers = {
        "Authorization": auth_header,
        "Content-Type": "application/json",
    }

    print("=== EPOCH LENS — DRY RUN (no API calls made, 0 Pollen spent) ===")
    print(f"Mode:               {mode}")
    if mode == "photo":
        print(f"Input photo:        {args.photo}")
    if args.theme:
        print(f"Theme / context:    {args.theme}")
    print(f"Eras:               {'auto (fallback: ' + ', '.join(eras) + ')' if auto_eras else ', '.join(eras)}")
    print(f"Style:              {args.style}")
    print(f"Size:               {effective_size}")
    print(f"Language:           {args.language or 'auto-detect'}")
    print(f"Similarity gate:    sim_prev >= {args.min_sim_prev:.2f}, sim_anchor >= {args.min_sim_anchor:.2f}")
    print(f"Auth source:        {auth_source}")
    print(f"Planned output dir: {output_dir}")
    print()

    step_num = 0
    total_planned_edits = len(eras) if mode == "photo" else len(eras) - 1
    total_planned_gens = 0 if mode == "photo" else 1
    total_planned_embeds = (len(eras) + 1) if mode == "photo" else len(eras)
    planner_calls = 0 if args.no_planner else 1

    # Step 1: Planner
    if not args.no_planner:
        step_num += 1
        planner_payload = build_planner_payload(
            mode=mode,
            theme=args.theme or "",
            eras=eras,
            auto_eras=auto_eras,
            style=args.style,
            language=args.language,
            text_model=args.text_model,
            anchor_label=args.anchor_label,
            photo_data_uri="<data:image/...;base64,REDACTED>" if mode == "photo" else None,
        )
        print(f"--- Request {step_num} — Era Planner ({args.text_model}) ---")
        print(f"POST {TEXT_ENDPOINT}")
        print(f"Headers: {json.dumps(headers)}")
        print("Body:")
        print(json.dumps(planner_payload, indent=2, ensure_ascii=False))
        print()

    # Step 2: Anchor image (theme mode) or local photo embedding (photo mode)
    if mode == "theme":
        step_num += 1
        gen_payload = build_image_gen_payload(
            prompt=f"<planned baseline prompt for era '{eras[0]}' of theme '{args.theme}'>",
            model=args.image_model,
            size=effective_size,
            image_format=args.image_format,
            seed=args.seed,
        )
        print(f"--- Request {step_num} — Anchor Image Generation ({eras[0]}) ---")
        print(f"POST {IMAGE_GEN_ENDPOINT}")
        print(f"Headers: {json.dumps(headers)}")
        print("Body:")
        print(json.dumps(gen_payload, indent=2, ensure_ascii=False))
        print()

    step_num += 1
    anchor_embed_payload = build_embedding_payload(
        image_data_uri=f"<data:image/...;base64 of {'input photo' if mode == 'photo' else f'era {eras[0]} anchor'}>",
        model=args.embed_model,
        dimensions=args.embed_dimensions,
    )
    print(f"--- Request {step_num} — Anchor Vector Embedding ({args.embed_model}) ---")
    print(f"POST {EMBED_ENDPOINT}")
    print(f"Headers: {json.dumps(headers)}")
    print("Body:")
    print(json.dumps(anchor_embed_payload, indent=2, ensure_ascii=False))
    print()

    # Step 3+: Chained edits + embeddings
    edit_eras = eras if mode == "photo" else eras[1:]
    prev_label = args.anchor_label if mode == "photo" else eras[0]
    for idx, era in enumerate(edit_eras, start=1):
        step_num += 1
        edit_payload = build_image_edit_payload(
            prompt=f"<camera-locked edit prompt transforming '{prev_label}' -> '{era}'>",
            source_data_uri=f"<data:image/...;base64 of previous frame '{prev_label}'>",
            model=args.edit_model,
            size=effective_size,
            image_format=args.image_format,
            seed=(args.seed + idx) if args.seed is not None else None,
        )
        print(f"--- Request {step_num} — Chained Edit ({prev_label} -> {era}) ---")
        print(f"POST {IMAGE_EDIT_ENDPOINT}")
        print(f"Headers: {json.dumps(headers)}")
        print("Body:")
        print(json.dumps(edit_payload, indent=2, ensure_ascii=False))
        print()

        step_num += 1
        emb_payload = build_embedding_payload(
            image_data_uri=f"<data:image/...;base64 of generated frame '{era}'>",
            model=args.embed_model,
            dimensions=args.embed_dimensions,
        )
        print(f"--- Request {step_num} — Similarity Verification Embedding ({era}) ---")
        print(f"POST {EMBED_ENDPOINT}")
        print(f"Headers: {json.dumps(headers)}")
        print("Body:")
        print(json.dumps(emb_payload, indent=2, ensure_ascii=False))
        print(
            f"Note: If sim_prev < {args.min_sim_prev:.2f} or sim_anchor < {args.min_sim_anchor:.2f}, "
            "automatically retries 1 chained edit + 1 embedding and flags low_similarity if still below threshold."
        )
        print()
        prev_label = era

    est = estimate_run_cost(
        text_model=args.text_model,
        image_model=args.image_model,
        edit_model=args.edit_model,
        embed_model=args.embed_model,
        planner_calls=planner_calls,
        planner_prompt_tokens=0,
        planner_completion_tokens=0,
        gen_calls=total_planned_gens,
        edit_calls=total_planned_edits,
        embed_calls=total_planned_embeds,
        embed_prompt_tokens=0,
    )
    print("--- Estimated Pollen Cost (no-retry baseline) ---")
    for item in est["items"]:
        p_txt = f"{item['pollen']:.6f} Pollen" if item["pollen"] is not None else "custom model"
        print(f"  - {item['step']} ({item['model']}, {item['calls']}x): {p_txt} [{item['detail']}]")
    print(f"  Total baseline estimate: {est['total_estimated_pollen']:.6f} Pollen")
    print()

    print("--- Planned Output Bundle (not created in --dry-run) ---")
    print(f"  - {output_dir / 'epoch-lens.html'}")
    print(f"  - {output_dir / 'report.md'}")
    print(f"  - {output_dir / 'verification.json'}")
    if mode == "photo":
        ext = Path(args.photo).suffix.lstrip(".") or "png"
        print(f"  - {output_dir / f'00-original.{ext}'}")
    for i, era in enumerate(eras, start=1):
        era_slug = slugify(era, 24, fallback=f"era-{i}")
        print(f"  - {output_dir / f'{i:02d}-{era_slug}.{args.image_format}'}")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="make_epoch_lens.py",
        description=(
            "Create a fixed-camera multi-era visual comparison bundle (offline HTML curtain "
            "slider + era images + vector-verified report) using Pollinations."
        ),
    )
    parser.add_argument(
        "theme",
        nargs="?",
        default="",
        help="Scene or theme text (required in theme mode; optional context in --photo mode).",
    )
    parser.add_argument(
        "--photo",
        default=None,
        help="Path to a local anchor photo to transform across eras (photo mode).",
    )
    parser.add_argument(
        "--anchor-label",
        default="Original",
        help='Label for the input photo frame in --photo mode (default: "Original").',
    )
    parser.add_argument(
        "--eras",
        default=None,
        help=(
            "Comma-separated list of eras/timelines (default: '1920,1970,2026,2126'), "
            "or 'auto' to let the text planner choose 4 fitting eras."
        ),
    )
    parser.add_argument(
        "--style",
        default=DEFAULT_STYLE,
        help=f'Visual style guidance (default: "{DEFAULT_STYLE}").',
    )
    parser.add_argument(
        "--language",
        default=None,
        help="Language for titles, captions, and report notes (default: auto-detect from theme).",
    )
    parser.add_argument(
        "--size",
        type=validate_size,
        default=None,
        help="Image dimensions WIDTHxHEIGHT or 'auto' (default: 1024x768 in theme mode, auto in photo mode).",
    )
    parser.add_argument(
        "--image-format",
        choices=["png", "webp"],
        default=DEFAULT_IMAGE_FORMAT,
        help=f"Output image format for generated/edited frames (default: {DEFAULT_IMAGE_FORMAT}).",
    )
    parser.add_argument(
        "--seed",
        type=int,
        default=None,
        help="Optional integer seed for reproducible image generation/editing.",
    )
    parser.add_argument(
        "--text-model",
        default=DEFAULT_TEXT_MODEL,
        help=f"Pollinations text/vision planner model (default: {DEFAULT_TEXT_MODEL}).",
    )
    parser.add_argument(
        "--image-model",
        default=DEFAULT_IMAGE_MODEL,
        help=f"Pollinations base image model for theme mode (default: {DEFAULT_IMAGE_MODEL}).",
    )
    parser.add_argument(
        "--edit-model",
        default=DEFAULT_EDIT_MODEL,
        help=f"Pollinations image editing model for chained eras (default: {DEFAULT_EDIT_MODEL}).",
    )
    parser.add_argument(
        "--embed-model",
        default=DEFAULT_EMBED_MODEL,
        help=f"Pollinations multimodal embedding model for verification (default: {DEFAULT_EMBED_MODEL}).",
    )
    parser.add_argument(
        "--embed-dimensions",
        type=int,
        default=DEFAULT_EMBED_DIMENSIONS,
        help=f"Embedding vector dimensions (Cohere supports 256/512/1024/1536; default: {DEFAULT_EMBED_DIMENSIONS}).",
    )
    parser.add_argument(
        "--min-sim-prev",
        type=float,
        default=DEFAULT_MIN_SIM_PREV,
        help=f"Minimum cosine similarity vs previous era before retrying once (default: {DEFAULT_MIN_SIM_PREV}).",
    )
    parser.add_argument(
        "--min-sim-anchor",
        type=float,
        default=DEFAULT_MIN_SIM_ANCHOR,
        help=f"Minimum cosine similarity vs anchor frame before retrying once (default: {DEFAULT_MIN_SIM_ANCHOR}).",
    )
    parser.add_argument(
        "--no-planner",
        action="store_true",
        help="Skip the text planner call and use deterministic camera-lock prompt templates.",
    )
    parser.add_argument(
        "--html-embed-mode",
        choices=["base64", "relative"],
        default="base64",
        help="How images are referenced inside epoch-lens.html (default: base64 for single-file offline portability).",
    )
    parser.add_argument(
        "-o",
        "--output-dir",
        default=None,
        help="Output directory for the bundle (default: ./epoch-lenses/<slug>).",
    )
    parser.add_argument(
        "--timeout",
        type=int,
        default=DEFAULT_TIMEOUT,
        help=f"HTTP timeout in seconds per API call (default: {DEFAULT_TIMEOUT}).",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Print every planned HTTP request without calling any API or writing files.",
    )
    parser.add_argument(
        "--rebuild-html",
        default=None,
        metavar="BUNDLE_DIR",
        help="Offline utility: re-render epoch-lens.html and report.md from an existing verification.json + local images (0 API calls).",
    )
    return parser


def run_rebuild_html(bundle_dir: Path, embed_mode: str) -> int:
    """Re-render epoch-lens.html and report.md offline from an existing verification.json."""
    manifest_path = bundle_dir / "verification.json"
    if not manifest_path.is_file():
        print(f"Error: verification.json not found in {bundle_dir}", file=sys.stderr)
        return 1
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        html_path, report_path, _ = write_bundle_outputs(
            manifest, bundle_dir, embed_mode=embed_mode
        )
        print(f"Rebuilt offline viewer: {html_path}")
        print(f"Rebuilt report:         {report_path}")
        return 0
    except (OSError, json.JSONDecodeError, EpochLensError) as err:
        print(f"Error rebuilding bundle: {err}", file=sys.stderr)
        return 1


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    if args.rebuild_html:
        return run_rebuild_html(Path(args.rebuild_html), args.html_embed_mode)

    args.theme = (args.theme or "").strip()
    mode = "photo" if args.photo else "theme"

    if mode == "theme" and not args.theme:
        print(
            "Error: provide a scene/theme text (theme mode) or --photo PATH (photo mode).",
            file=sys.stderr,
        )
        return 2

    photo_path: Path | None = None
    if mode == "photo":
        photo_path = Path(args.photo).expanduser()
        if not photo_path.is_file():
            print(f"Error: input photo not found: {photo_path}", file=sys.stderr)
            return 2

    try:
        eras, auto_eras = parse_eras_arg(args.eras)
    except EpochLensError as err:
        print(f"Error: {err}", file=sys.stderr)
        return 2

    effective_size = args.size or ("auto" if mode == "photo" else DEFAULT_SIZE)
    slug_source = args.theme if args.theme else (photo_path.stem if photo_path else "epoch-lens")
    output_dir = (
        Path(args.output_dir)
        if args.output_dir
        else Path("epoch-lenses") / slugify(slug_source)
    )

    if args.dry_run:
        print_dry_run(
            args,
            mode=mode,
            eras=eras,
            auto_eras=auto_eras,
            output_dir=output_dir,
            effective_size=effective_size,
        )
        return 0

    api_key, auth_source = resolve_auth()
    if not api_key:
        print_auth_instructions()
        return 1

    if api_key.startswith("pk_"):
        print(
            f"Warning: Credential from {auth_source} starts with 'pk_' (Publishable App Key). "
            "Direct generation requests require a secret key ('sk_'). "
            "Run 'polli auth login' or use a secret key from https://enter.pollinations.ai/keys.",
            file=sys.stderr,
        )

    try:
        planner_calls = 0
        planner_prompt_tokens = 0
        planner_completion_tokens = 0
        gen_calls = 0
        edit_calls = 0
        embed_calls = 0
        embed_prompt_tokens = 0

        photo_bytes: bytes | None = None
        photo_media_type = "image/png"
        photo_data_uri: str | None = None
        if mode == "photo" and photo_path is not None:
            photo_bytes = photo_path.read_bytes()
            photo_media_type = detect_media_type(photo_path, photo_bytes)
            photo_data_uri = bytes_to_data_uri(photo_bytes, photo_media_type)

        # 1. Plan eras & camera-locked prompts (with automatic fallback)
        if args.no_planner:
            plan = build_fallback_plan(
                mode=mode,
                theme=args.theme,
                eras=eras,
                style=args.style,
                anchor_label=args.anchor_label,
            )
            print("[Planner] Skipped (--no-planner); using deterministic camera-lock prompt templates.")
        else:
            print(f"[Planner] Planning {len(eras)} eras with {args.text_model}...")
            planner_calls += 1
            planner_photo_uri = (
                photo_data_uri
                if (photo_data_uri and photo_bytes is not None and len(photo_bytes) <= 2_500_000)
                else None
            )
            planner_payload = build_planner_payload(
                mode=mode,
                theme=args.theme,
                eras=eras,
                auto_eras=auto_eras,
                style=args.style,
                language=args.language,
                text_model=args.text_model,
                anchor_label=args.anchor_label,
                photo_data_uri=planner_photo_uri,
            )
            try:
                planner_raw, _ = http_post_json(
                    TEXT_ENDPOINT, planner_payload, api_key, args.timeout, "Era planning"
                )
                plan, tok = parse_planner_response(
                    planner_raw,
                    mode=mode,
                    theme=args.theme,
                    eras=eras,
                    auto_eras=auto_eras,
                    style=args.style,
                    anchor_label=args.anchor_label,
                )
                planner_prompt_tokens += tok["prompt_tokens"]
                planner_completion_tokens += tok["completion_tokens"]
                if plan["planner_status"] == "fallback":
                    print(
                        "[Planner] Model response could not be parsed cleanly; "
                        "fell back to default era sequence & camera-lock templates.",
                        file=sys.stderr,
                    )
            except EpochLensError as plan_err:
                print(
                    f"[Planner] Warning: {plan_err}\n"
                    "[Planner] Falling back to default era sequence & camera-lock templates.",
                    file=sys.stderr,
                )
                plan = build_fallback_plan(
                    mode=mode,
                    theme=args.theme,
                    eras=eras,
                    style=args.style,
                    anchor_label=args.anchor_label,
                )

        output_dir.mkdir(parents=True, exist_ok=True)
        frames_records: list[dict[str, Any]] = []
        planned_eras: list[dict[str, str]] = plan["eras"]

        # 2. Establish anchor frame + compute anchor embedding
        if mode == "photo":
            assert photo_path is not None and photo_bytes is not None and photo_data_uri is not None
            anchor_ext = MEDIA_TYPE_TO_EXT.get(photo_media_type, photo_path.suffix.lstrip(".") or "png")
            anchor_filename = f"00-original.{anchor_ext}"
            anchor_dest = output_dir / anchor_filename
            shutil.copyfile(photo_path, anchor_dest)
            anchor_bytes = photo_bytes
            anchor_data_uri = photo_data_uri

            print(f"[Anchor] Embedding input photo with {args.embed_model}...")
            embed_calls += 1
            anchor_emb_raw, _ = http_post_json(
                EMBED_ENDPOINT,
                build_embedding_payload(
                    image_data_uri=anchor_data_uri,
                    model=args.embed_model,
                    dimensions=args.embed_dimensions,
                ),
                api_key,
                args.timeout,
                "Anchor photo embedding",
            )
            anchor_vec, tok = extract_embedding_vector(anchor_emb_raw)
            embed_prompt_tokens += tok

            frames_records.append(
                {
                    "era": plan["anchor_label"],
                    "title": "Source Anchor Photograph",
                    "filename": anchor_filename,
                    "prompt": "",
                    "caption": f"Original input photograph ({photo_path.name}) used as the locked camera reference.",
                    "sim_prev": None,
                    "sim_anchor": 1.0,
                    "retried": False,
                    "status": "anchor",
                    "attempts": [],
                }
            )
            edit_plan_items = planned_eras
            file_index_start = 1
        else:
            first_era = planned_eras[0]
            print(f"[1/{len(planned_eras)}] Generating anchor era '{first_era['era']}' with {args.image_model}...")
            gen_calls += 1
            gen_raw, _ = http_post_json(
                IMAGE_GEN_ENDPOINT,
                build_image_gen_payload(
                    prompt=first_era["prompt"],
                    model=args.image_model,
                    size=effective_size,
                    image_format=args.image_format,
                    seed=args.seed,
                ),
                api_key,
                args.timeout,
                f"Anchor image generation ({first_era['era']})",
            )
            anchor_bytes, anchor_ext = extract_image_bytes(
                gen_raw, args.image_format, args.timeout
            )
            anchor_filename = f"01-{slugify(first_era['era'], 24, fallback='era-1')}.{anchor_ext}"
            (output_dir / anchor_filename).write_bytes(anchor_bytes)
            anchor_mt = detect_media_type(Path(anchor_filename), anchor_bytes)
            anchor_data_uri = bytes_to_data_uri(anchor_bytes, anchor_mt)

            print(f"[1/{len(planned_eras)}] Embedding anchor image with {args.embed_model}...")
            embed_calls += 1
            anchor_emb_raw, _ = http_post_json(
                EMBED_ENDPOINT,
                build_embedding_payload(
                    image_data_uri=anchor_data_uri,
                    model=args.embed_model,
                    dimensions=args.embed_dimensions,
                ),
                api_key,
                args.timeout,
                f"Anchor embedding ({first_era['era']})",
            )
            anchor_vec, tok = extract_embedding_vector(anchor_emb_raw)
            embed_prompt_tokens += tok

            frames_records.append(
                {
                    "era": first_era["era"],
                    "title": first_era["title"],
                    "filename": anchor_filename,
                    "prompt": first_era["prompt"],
                    "caption": first_era["caption"],
                    "sim_prev": None,
                    "sim_anchor": 1.0,
                    "retried": False,
                    "status": "anchor",
                    "attempts": [],
                }
            )
            edit_plan_items = planned_eras[1:]
            file_index_start = 2

        # 3. Chained image editing + vector similarity verification with 1 automatic retry
        prev_data_uri = anchor_data_uri
        prev_vec = anchor_vec
        total_steps = len(planned_eras)

        for offset, era_item in enumerate(edit_plan_items):
            file_idx = file_index_start + offset
            step_idx = offset + (1 if mode == "photo" else 2)
            era_label = era_item["era"]
            base_prompt = era_item["prompt"]

            attempts_log: list[dict[str, Any]] = []
            best_candidate: dict[str, Any] | None = None

            for attempt_num in (1, 2):
                is_retry = attempt_num == 2
                if not is_retry:
                    source_uri = prev_data_uri
                    used_prompt = base_prompt
                    attempt_seed = (args.seed + file_idx) if args.seed is not None else None
                    print(
                        f"[{step_idx}/{total_steps}] Editing chained era '{era_label}' "
                        f"with {args.edit_model}..."
                    )
                else:
                    # If anchor drift triggered retry, re-anchor from anchor_data_uri to reset framing
                    last = attempts_log[-1]
                    reanchor = (last["sim_anchor"] < args.min_sim_anchor) and (prev_data_uri != anchor_data_uri)
                    source_uri = anchor_data_uri if reanchor else prev_data_uri
                    used_prompt = reinforce_camera_lock_prompt(
                        base_prompt, plan["camera_invariants"], reanchored=reanchor
                    )
                    attempt_seed = (args.seed + file_idx + 1000) if args.seed is not None else None
                    print(
                        f"[{step_idx}/{total_steps}] Similarity below threshold "
                        f"(sim_prev={last['sim_prev']:.3f}, sim_anchor={last['sim_anchor']:.3f}); "
                        f"retrying '{era_label}' once ({'re-anchored' if reanchor else 'reinforced lock'})..."
                    )

                edit_calls += 1
                edit_raw, _ = http_post_json(
                    IMAGE_EDIT_ENDPOINT,
                    build_image_edit_payload(
                        prompt=used_prompt,
                        source_data_uri=source_uri,
                        model=args.edit_model,
                        size=effective_size,
                        image_format=args.image_format,
                        seed=attempt_seed,
                    ),
                    api_key,
                    args.timeout,
                    f"Image edit ({era_label}, attempt {attempt_num})",
                )
                cand_bytes, cand_ext = extract_image_bytes(
                    edit_raw, args.image_format, args.timeout
                )
                cand_mt = detect_media_type(Path(f"frame.{cand_ext}"), cand_bytes)
                cand_uri = bytes_to_data_uri(cand_bytes, cand_mt)

                embed_calls += 1
                emb_raw, _ = http_post_json(
                    EMBED_ENDPOINT,
                    build_embedding_payload(
                        image_data_uri=cand_uri,
                        model=args.embed_model,
                        dimensions=args.embed_dimensions,
                    ),
                    api_key,
                    args.timeout,
                    f"Embedding ({era_label}, attempt {attempt_num})",
                )
                cand_vec, tok = extract_embedding_vector(emb_raw)
                embed_prompt_tokens += tok

                sim_prev = round(cosine_similarity(cand_vec, prev_vec), 4)
                sim_anchor = round(cosine_similarity(cand_vec, anchor_vec), 4)
                passed = (sim_prev >= args.min_sim_prev) and (sim_anchor >= args.min_sim_anchor)
                combined_score = min(sim_prev, sim_anchor)

                attempts_log.append(
                    {
                        "attempt": attempt_num,
                        "sim_prev": sim_prev,
                        "sim_anchor": sim_anchor,
                        "passed": passed,
                    }
                )
                candidate = {
                    "bytes": cand_bytes,
                    "ext": cand_ext,
                    "uri": cand_uri,
                    "vec": cand_vec,
                    "prompt": used_prompt,
                    "sim_prev": sim_prev,
                    "sim_anchor": sim_anchor,
                    "passed": passed,
                    "score": combined_score,
                }
                if best_candidate is None or candidate["score"] > best_candidate["score"]:
                    best_candidate = candidate

                if passed:
                    break

            assert best_candidate is not None
            retried = len(attempts_log) > 1
            if best_candidate["passed"]:
                status = "pass_after_retry" if retried else "pass"
            else:
                status = "low_similarity"
                print(
                    f"[{step_idx}/{total_steps}] Warning: '{era_label}' stayed below threshold "
                    f"(best sim_prev={best_candidate['sim_prev']:.3f}, "
                    f"sim_anchor={best_candidate['sim_anchor']:.3f}); marking as low_similarity.",
                    file=sys.stderr,
                )

            frame_filename = f"{file_idx:02d}-{slugify(era_label, 24, fallback=f'era-{file_idx}')}.{best_candidate['ext']}"
            (output_dir / frame_filename).write_bytes(best_candidate["bytes"])

            frames_records.append(
                {
                    "era": era_label,
                    "title": era_item["title"],
                    "filename": frame_filename,
                    "prompt": best_candidate["prompt"],
                    "caption": era_item["caption"],
                    "sim_prev": best_candidate["sim_prev"],
                    "sim_anchor": best_candidate["sim_anchor"],
                    "retried": retried,
                    "status": status,
                    "attempts": attempts_log,
                }
            )

            # Advance chain to the selected frame
            prev_data_uri = best_candidate["uri"]
            prev_vec = best_candidate["vec"]

        # 4. Assemble manifest, cost estimate, HTML curtain viewer, and report.md
        cost_estimate = estimate_run_cost(
            text_model=args.text_model,
            image_model=args.image_model,
            edit_model=args.edit_model,
            embed_model=args.embed_model,
            planner_calls=planner_calls,
            planner_prompt_tokens=planner_prompt_tokens,
            planner_completion_tokens=planner_completion_tokens,
            gen_calls=gen_calls,
            edit_calls=edit_calls,
            embed_calls=embed_calls,
            embed_prompt_tokens=embed_prompt_tokens,
        )

        manifest: dict[str, Any] = {
            "tool": "epoch-lens",
            "version": "1.0.0",
            "created_at": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "mode": mode,
            "theme": args.theme,
            "source_photo": str(photo_path) if photo_path else None,
            "title": plan["title"],
            "camera_invariants": plan["camera_invariants"],
            "planner_status": plan["planner_status"],
            "models": {
                "text": args.text_model,
                "image": args.image_model,
                "edit": args.edit_model,
                "embed": args.embed_model,
            },
            "thresholds": {
                "min_sim_prev": args.min_sim_prev,
                "min_sim_anchor": args.min_sim_anchor,
            },
            "frames": frames_records,
            "cost_estimate": cost_estimate,
        }

        html_path, report_path, verification_path = write_bundle_outputs(
            manifest, output_dir, embed_mode=args.html_embed_mode
        )

        print()
        print(f"Epoch Lens ready: {plan['title']}")
        print(f"  Viewer (HTML):  {html_path}")
        print(f"  Report (MD):    {report_path}")
        print(f"  Verification:   {verification_path}")
        print(f"  Frames written: {len(frames_records)}")
        print(f"  Est. cost:      {cost_estimate['total_estimated_pollen']:.6f} Pollen")
        return 0

    except EpochLensError as err:
        print(f"Error: {err}", file=sys.stderr)
        return 1
    except OSError as err:
        print(f"Error reading/writing files in {output_dir}: {err}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
