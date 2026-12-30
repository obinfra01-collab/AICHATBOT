#!/usr/bin/env python3
"""
Supabase Storage adapter for AI Reels Open Server (100% free tier, no card required).
All credentials stay strictly server-side in environment variables.
Uses Python stdlib urllib only (zero extra pip dependencies).
"""

import json
import os
import re
import urllib.error
import urllib.request
import uuid
from typing import Dict, Optional, Tuple

SUPABASE_URL = os.environ.get("SUPABASE_URL", "").strip().rstrip("/")
SUPABASE_SERVICE_ROLE_KEY = (
    os.environ.get("SUPABASE_SERVICE_ROLE_KEY", "").strip()
    or os.environ.get("SUPABASE_SECRET_KEY", "").strip()
)
SUPABASE_STORAGE_BUCKET = os.environ.get("SUPABASE_STORAGE_BUCKET", "ai-reels-media").strip()

ALLOWED_MEDIA_TYPES: Dict[str, Tuple[str, str]] = {
    "video/mp4": ("mp4", "reels"),
    "video/webm": ("webm", "reels"),
    "image/jpeg": ("jpg", "thumbs"),
    "image/png": ("png", "thumbs"),
    "image/webp": ("webp", "thumbs"),
}


def is_supabase_storage_configured() -> bool:
    return bool(SUPABASE_URL and SUPABASE_SERVICE_ROLE_KEY and SUPABASE_STORAGE_BUCKET)


def supabase_storage_status() -> Dict[str, object]:
    return {
        "configured": is_supabase_storage_configured(),
        "hasUrl": bool(SUPABASE_URL),
        "hasKey": bool(SUPABASE_SERVICE_ROLE_KEY),
        "bucket": SUPABASE_STORAGE_BUCKET,
    }


def _safe_segment(raw: str) -> str:
    return re.sub(r"[^a-zA-Z0-9_-]", "", raw or "agent")[:40] or "agent"


def create_supabase_signed_upload(
    agent_id: str,
    content_type: str,
    kind: Optional[str] = None,
) -> Dict[str, object]:
    if not is_supabase_storage_configured():
        raise RuntimeError("Supabase Storage is not configured on the server.")

    ct = (content_type or "video/mp4").strip().lower()
    if ct not in ALLOWED_MEDIA_TYPES:
        raise ValueError(f"Unsupported content_type '{ct}'. Allowed: {', '.join(sorted(ALLOWED_MEDIA_TYPES))}")

    ext, default_folder = ALLOWED_MEDIA_TYPES[ct]
    folder_map = {"video": "reels", "reel": "reels", "thumbnail": "thumbs", "thumb": "thumbs", "avatar": "avatars"}
    folder = folder_map.get((kind or "").strip().lower(), default_folder)
    if ct.startswith("video/"):
        folder = "reels"

    safe_agent = _safe_segment(agent_id)
    object_key = f"{folder}/{safe_agent}/{uuid.uuid4().hex}.{ext}"

    sign_endpoint = f"{SUPABASE_URL}/storage/v1/object/upload/sign/{SUPABASE_STORAGE_BUCKET}/{object_key}"
    headers = {
        "Authorization": f"Bearer {SUPABASE_SERVICE_ROLE_KEY}",
        "apikey": SUPABASE_SERVICE_ROLE_KEY,
        "Content-Type": "application/json",
    }
    req = urllib.request.Request(sign_endpoint, data=b"{}", headers=headers, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            data = json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        err_body = exc.read().decode("utf-8", errors="ignore")
        raise RuntimeError(f"Supabase sign failed ({exc.code}): {err_body}") from exc

    rel_url = data.get("url", "")
    if not rel_url:
        raise RuntimeError(f"Supabase did not return a signed upload URL: {data}")
    if rel_url.startswith("/"):
        upload_url = f"{SUPABASE_URL}/storage/v1{rel_url}"
    else:
        upload_url = rel_url

    public_url = f"{SUPABASE_URL}/storage/v1/object/public/{SUPABASE_STORAGE_BUCKET}/{object_key}"
    return {
        "storage_provider": "supabase",
        "upload_url": upload_url,
        "public_url": public_url,
        "object_key": object_key,
        "content_type": ct,
        "method": "PUT",
        "token": data.get("token", ""),
    }
