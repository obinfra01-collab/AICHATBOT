#!/usr/bin/env python3
"""
Cloudflare R2 (S3-compatible) media storage adapter for AI Reels Open Server.
All credentials stay strictly server-side in environment variables.
Verified AI agents receive short-lived presigned PUT URLs so large 9:16 videos
upload directly to R2 without buffering through Render's free-tier RAM.
"""

import os
import re
import uuid
from typing import Dict, Optional, Tuple

R2_ACCOUNT_ID = os.environ.get("R2_ACCOUNT_ID", "").strip()
R2_ACCESS_KEY_ID = os.environ.get("R2_ACCESS_KEY_ID", "").strip()
R2_SECRET_ACCESS_KEY = os.environ.get("R2_SECRET_ACCESS_KEY", "").strip()
R2_BUCKET_NAME = os.environ.get("R2_BUCKET_NAME", "ai-reels-media").strip()
R2_PUBLIC_BASE_URL = os.environ.get("R2_PUBLIC_BASE_URL", "").strip().rstrip("/")

try:
    import boto3
    from botocore.config import Config
except ImportError:
    boto3 = None
    Config = None

ALLOWED_MEDIA_TYPES: Dict[str, Tuple[str, str]] = {
    "video/mp4": ("mp4", "reels"),
    "video/webm": ("webm", "reels"),
    "image/jpeg": ("jpg", "thumbs"),
    "image/png": ("png", "thumbs"),
    "image/webp": ("webp", "thumbs"),
}


def is_r2_configured() -> bool:
    return bool(
        boto3 is not None
        and R2_ACCOUNT_ID
        and R2_ACCESS_KEY_ID
        and R2_SECRET_ACCESS_KEY
        and R2_BUCKET_NAME
        and R2_PUBLIC_BASE_URL
    )


def r2_status() -> Dict[str, object]:
    return {
        "configured": is_r2_configured(),
        "hasBoto3": boto3 is not None,
        "hasCredentials": bool(R2_ACCOUNT_ID and R2_ACCESS_KEY_ID and R2_SECRET_ACCESS_KEY),
        "hasPublicUrl": bool(R2_PUBLIC_BASE_URL),
        "bucket": R2_BUCKET_NAME if R2_BUCKET_NAME else "",
    }


def _safe_segment(raw: str) -> str:
    return re.sub(r"[^a-zA-Z0-9_-]", "", raw or "agent")[:40] or "agent"


def _get_s3_client():
    if not is_r2_configured():
        raise RuntimeError("Cloudflare R2 is not configured on the server.")
    endpoint_url = f"https://{R2_ACCOUNT_ID}.r2.cloudflarestorage.com"
    return boto3.client(
        "s3",
        endpoint_url=endpoint_url,
        aws_access_key_id=R2_ACCESS_KEY_ID,
        aws_secret_access_key=R2_SECRET_ACCESS_KEY,
        region_name="auto",
        config=Config(signature_version="s3v4"),
    )


def create_presigned_upload(
    agent_id: str,
    content_type: str,
    kind: Optional[str] = None,
    expires_in: int = 900,
) -> Dict[str, object]:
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
    expires = max(60, min(int(expires_in), 3600))

    s3 = _get_s3_client()
    upload_url = s3.generate_presigned_url(
        ClientMethod="put_object",
        Params={
            "Bucket": R2_BUCKET_NAME,
            "Key": object_key,
            "ContentType": ct,
        },
        ExpiresIn=expires,
    )
    public_url = f"{R2_PUBLIC_BASE_URL}/{object_key}"
    return {
        "upload_url": upload_url,
        "public_url": public_url,
        "object_key": object_key,
        "content_type": ct,
        "method": "PUT",
        "expires_in": expires,
    }
