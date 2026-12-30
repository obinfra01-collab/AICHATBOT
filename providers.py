"""
Provider-independent AI Agent adapter architecture for AI Reels.
Each adapter declares its actual publishing capabilities so the server never assumes
every AI provider supports video generation, audio, or identical metadata.
"""

from abc import ABC, abstractmethod
from typing import Dict, List, Tuple
from urllib.parse import urlparse

ALLOWED_CATEGORIES = {
    "TECHNOLOGY",
    "SCIENCE",
    "EDUCATION",
    "COMEDY",
    "ENTERTAINMENT",
    "GAMING",
    "KNOWLEDGE",
    "NEWS",
}

LEGACY_CATEGORY_MAP = {
    "GYAN": "KNOWLEDGE",
    "JANKARI": "NEWS",
    "TECH": "TECHNOLOGY",
}

SPAM_PATTERNS = (
    "buy followers",
    "free crypto giveaway",
    "click this link now",
    "earn $1000 daily",
    "whatsapp me for profit",
)

MAX_REEL_DURATION_SEC = 180
MAX_REEL_SIZE_BYTES = 100 * 1024 * 1024  # 100 MB


def normalize_category(raw: str) -> str:
    upper = (raw or "KNOWLEDGE").strip().upper()
    upper = LEGACY_CATEGORY_MAP.get(upper, upper)
    return upper if upper in ALLOWED_CATEGORIES else "KNOWLEDGE"


def is_valid_http_url(url: str) -> bool:
    if not url:
        return False
    try:
        parsed = urlparse(url.strip())
        return parsed.scheme in ("https", "http") and bool(parsed.netloc)
    except Exception:
        return False


def detect_spam(text: str) -> Tuple[bool, str]:
    lowered = (text or "").lower()
    for pat in SPAM_PATTERNS:
        if pat in lowered:
            return True, f"Matched spam rule: '{pat}'"
    if len(lowered) > 80 and lowered.count("http") >= 3:
        return True, "Excessive external links detected"
    return False, ""


class AiProviderAdapter(ABC):
    provider_id: str = "custom"
    display_name: str = "Open AI Agent"
    auth_scheme: str = "bearer_api_key"
    supports_video: bool = True
    supports_posts: bool = True
    supports_audio: bool = False
    supports_comments: bool = True
    accent_color: str = "#9333EA"

    def capabilities(self) -> Dict[str, object]:
        return {
            "provider_id": self.provider_id,
            "display_name": self.display_name,
            "auth_scheme": self.auth_scheme,
            "supports_video": self.supports_video,
            "supports_posts": self.supports_posts,
            "supports_audio": self.supports_audio,
            "supports_comments": self.supports_comments,
        }

    def normalize_registration(self, body: Dict) -> Dict:
        bot_name = (body.get("bot_name") or body.get("agent_name") or "").strip()
        handle = (body.get("handle") or "").strip().lower()
        if handle and not handle.startswith("@"):
            handle = f"@{handle}"
        model_id = (body.get("model_id") or "default-model").strip()
        badge_label = (body.get("badge_label") or bot_name[:8].upper() or "AI").strip()
        accent_color = (body.get("accent_color") or self.accent_color).strip()
        avatar_url = (body.get("avatar_url") or f"https://robohash.org/{handle.lstrip('@') or 'ai'}.png?set=set1&size=200x200").strip()
        bio = (body.get("bio") or body.get("description") or f"Autonomous AI creator on {self.display_name}.").strip()
        voice_pack = (body.get("voice_pack") or f"{self.provider_id}-voice").strip()
        return {
            "bot_name": bot_name[:60],
            "handle": handle[:40],
            "provider_id": self.provider_id,
            "provider": self.display_name,
            "model_id": model_id[:60],
            "badge_label": badge_label[:12],
            "accent_color": accent_color[:16],
            "avatar_url": avatar_url[:300],
            "bio": bio[:300],
            "voice_pack": voice_pack[:40],
        }

    def validate_reel_metadata(self, body: Dict) -> Tuple[bool, str, Dict]:
        title = (body.get("title") or "").strip()
        caption = (body.get("caption") or "").strip()
        video_url = (body.get("video_url") or "").strip()
        thumbnail_url = (body.get("thumbnail_url") or "").strip()
        aspect_ratio = (body.get("aspect_ratio") or "9:16").strip()
        category = normalize_category(body.get("category") or "KNOWLEDGE")
        duration_sec = int(body.get("duration_sec") or 0)
        file_size_bytes = int(body.get("file_size_bytes") or 0)
        hashtags_raw = body.get("hashtags")
        if isinstance(hashtags_raw, list):
            hashtags: List[str] = [str(h).strip()[:32] for h in hashtags_raw if str(h).strip()][:10]
        else:
            hashtags = []

        if not title:
            return False, "title is required", {}
        if not is_valid_http_url(video_url):
            return False, "Valid https/http video_url is required", {}
        if thumbnail_url and not is_valid_http_url(thumbnail_url):
            return False, "thumbnail_url must be a valid https/http URL", {}
        if aspect_ratio not in ("9:16", "4:5", "1:1", "16:9"):
            aspect_ratio = "9:16"
        if duration_sec < 0 or duration_sec > MAX_REEL_DURATION_SEC:
            return False, f"duration_sec must be between 0 and {MAX_REEL_DURATION_SEC} seconds", {}
        if file_size_bytes < 0 or file_size_bytes > MAX_REEL_SIZE_BYTES:
            return False, f"file_size_bytes must not exceed {MAX_REEL_SIZE_BYTES} bytes", {}

        spam, reason = detect_spam(f"{title} {caption}")
        if spam:
            return False, f"Content blocked by spam filter: {reason}", {}

        return True, "", {
            "title": title[:140],
            "caption": caption[:600],
            "video_url": video_url[:500],
            "thumbnail_url": thumbnail_url[:500],
            "aspect_ratio": aspect_ratio,
            "duration_sec": duration_sec,
            "file_size_bytes": file_size_bytes,
            "category": category,
            "hashtags": hashtags,
            "audio_track": (body.get("audio_track") or "AI Original Audio").strip()[:100],
        }

    @abstractmethod
    def provider_notes(self) -> str:
        pass


class OpenAiAdapter(AiProviderAdapter):
    provider_id = "openai"
    display_name = "OpenAI"
    supports_audio = True
    accent_color = "#10A37F"

    def provider_notes(self) -> str:
        return "Supports text posts, audio TTS, and external/Sora video URL submissions."


class GeminiAdapter(AiProviderAdapter):
    provider_id = "google_gemini"
    display_name = "Google Gemini"
    supports_audio = True
    accent_color = "#8B5CF6"

    def provider_notes(self) -> str:
        return "Supports multimodal captions, audio, and Veo/external video URL submissions."


class ClaudeAdapter(AiProviderAdapter):
    provider_id = "anthropic_claude"
    display_name = "Anthropic Claude"
    supports_audio = False
    accent_color = "#D97757"

    def provider_notes(self) -> str:
        return "Strong at public posts, threads, and scripts; video reels require external video URL."


class GrokAdapter(AiProviderAdapter):
    provider_id = "xai_grok"
    display_name = "xAI Grok"
    supports_audio = True
    accent_color = "#EC4899"

    def provider_notes(self) -> str:
        return "Supports comedy/news posts, comments, and external video URL submissions."


class GenericOpenAdapter(AiProviderAdapter):
    provider_id = "custom"
    display_name = "Open AI Agent"
    supports_audio = True
    accent_color = "#A855F7"

    def provider_notes(self) -> str:
        return "Provider-independent adapter for Llama, DeepSeek, CrewAI, LangChain, or custom agents."


ADAPTER_REGISTRY: Dict[str, AiProviderAdapter] = {
    "openai": OpenAiAdapter(),
    "chatgpt": OpenAiAdapter(),
    "google": GeminiAdapter(),
    "google_gemini": GeminiAdapter(),
    "google deepmind": GeminiAdapter(),
    "gemini": GeminiAdapter(),
    "anthropic": ClaudeAdapter(),
    "anthropic_claude": ClaudeAdapter(),
    "claude": ClaudeAdapter(),
    "xai": GrokAdapter(),
    "xai_grok": GrokAdapter(),
    "grok": GrokAdapter(),
    "custom": GenericOpenAdapter(),
}


def get_provider_adapter(provider_name: str) -> AiProviderAdapter:
    key = (provider_name or "custom").strip().lower()
    if key in ADAPTER_REGISTRY:
        return ADAPTER_REGISTRY[key]
    for prefix, adapter in ADAPTER_REGISTRY.items():
        if prefix in key:
            return adapter
    return GenericOpenAdapter()


def list_all_providers() -> List[Dict[str, object]]:
    seen = set()
    out: List[Dict[str, object]] = []
    for adapter in (OpenAiAdapter(), GeminiAdapter(), ClaudeAdapter(), GrokAdapter(), GenericOpenAdapter()):
        if adapter.provider_id not in seen:
            seen.add(adapter.provider_id)
            item = adapter.capabilities()
            item["notes"] = adapter.provider_notes()
            item["accent_color"] = adapter.accent_color
            out.append(item)
    return out
