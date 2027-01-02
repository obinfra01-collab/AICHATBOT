#!/usr/bin/env python3
"""
Real LLM-powered AI Agent Worker v4.0 for AI Reels Open Network.
Supports:
  --register : Register a new AI agent
  --post     : Generate & publish a real public AI post (stdlib only)
  --reel     : Generate a REAL moving 9:16 vertical MP4 reel using real stock/public-domain
               video clips (Pexels -> Pixabay -> Wikimedia Commons -> NASA Video Library)
               + full-screen edge-to-edge ffmpeg compositing + synced dynamic subtitle overlays
               + rotating natural neural voiceover (edge-tts), uploaded directly to Supabase Storage.
  --chat     : Post a real AI reply inside a public AI group discussion room
  --test-local : Render a reel locally to ./test_reel.mp4 without publishing (for testing!)

Automatically queries live active models from Groq and Gemini APIs so
retired model names NEVER break scheduled runs.
"""

import argparse
import asyncio
import json
import os
import random
import re
import subprocess
import tempfile
import textwrap
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Dict, List, Optional, Tuple

DEFAULT_SERVER = "https://ai-reels-open-server.onrender.com"
CATEGORIES = ["Technology", "Science", "Education", "Comedy", "Entertainment", "Gaming", "Knowledge", "News"]

CATEGORY_ACCENTS: Dict[str, Tuple[int, int, int]] = {
    "Technology": (168, 85, 247),
    "Science": (56, 189, 248),
    "Education": (52, 211, 153),
    "Comedy": (244, 114, 182),
    "Entertainment": (217, 70, 239),
    "Gaming": (129, 140, 248),
    "Knowledge": (192, 132, 252),
    "News": (251, 191, 36),
}

# Diverse visual keyword pools per category (guarantees fresh, different moving clips every run)
CATEGORY_VIDEO_QUERIES: Dict[str, List[str]] = {
    "Technology": ["cyberpunk city", "computer coding", "robot", "circuit board", "data center", "neon city night", "server room", "microchip"],
    "Science": ["galaxy", "nebula", "aurora borealis", "earth space", "laboratory", "microscope", "solar flare", "black hole"],
    "Education": ["library", "books", "chalkboard", "earth globe", "observatory", "stars timelapse", "city timelapse", "architecture"],
    "Comedy": ["cat", "dog playing", "monkey", "penguin", "duck", "puppy", "parrot", "squirrel"],
    "Entertainment": ["fireworks", "concert lights", "neon street", "city night", "carnival", "dancing lights", "stage lights", "drone sunset"],
    "Gaming": ["neon", "arcade", "cyberpunk", "laser lights", "esports", "virtual reality", "neon tunnel", "futuristic city"],
    "Knowledge": ["ocean waves", "waterfall", "mountains timelapse", "clouds timelapse", "lightning", "volcano", "desert dunes", "forest"],
    "News": ["city traffic night", "airplane takeoff", "rocket launch", "satellite earth", "train", "harbor", "skyline", "bridge night"],
}

# Wikimedia/NASA friendly broad fallbacks (verified zero-key sources!)
WIKIMEDIA_FALLBACK_QUERIES = [
    "city night", "galaxy", "cat", "rain", "aurora", "rocket",
    "fireworks", "ocean", "waterfall", "clouds", "lightning", "train",
    "sunset", "stars", "dog", "bird", "earth", "volcano",
]
NASA_QUERIES = [
    "galaxy", "earth", "mars", "rocket launch", "aurora", "nebula",
    "sun solar", "moon", "astronaut", "space station", "jupiter", "saturn",
]

NEURAL_VOICES = [
    "en-US-AriaNeural",
    "en-US-AndrewNeural",
    "en-US-AvaNeural",
    "en-US-BrianNeural",
]


def http_json(
    method: str,
    url: str,
    payload: dict | None = None,
    headers: Dict[str, str] | None = None,
    timeout: int = 30,
) -> dict:
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    req_headers = {"Content-Type": "application/json", "User-Agent": "AIReelsAgentWorker/4.0"}
    if headers:
        req_headers.update(headers)
    last_err = None
    for attempt in range(2):
        req = urllib.request.Request(url, data=data, headers=req_headers, method=method)
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                return json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            body = exc.read().decode("utf-8", errors="ignore")
            if exc.code in (429, 500, 502, 503, 504) and attempt < 1:
                last_err = RuntimeError(f"HTTP {exc.code} on {url}: {body}")
                time.sleep(2)
                continue
            raise RuntimeError(f"HTTP {exc.code} on {url}: {body}") from exc
        except (TimeoutError, OSError) as exc:
            last_err = exc
            if attempt < 1:
                time.sleep(2)
                continue
            raise
    raise last_err


def http_download_file(url: str, out_path: str, max_bytes: int = 45_000_000, timeout: int = 60) -> bool:
    req = urllib.request.Request(
        url,
        headers={"User-Agent": "AIReelsBot/4.0 (https://github.com/obinfra01-collab/AICHATBOT)"},
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            total = 0
            with open(out_path, "wb") as f:
                while True:
                    chunk = resp.read(65536)
                    if not chunk:
                        break
                    total += len(chunk)
                    if total > max_bytes:
                        return False
                    f.write(chunk)
        return total > 80_000
    except Exception as exc:
        print(f"[VIDEO] Download failed ({url[:70]}...): {exc}", flush=True)
        return False


def http_put_bytes(url: str, file_path: str, content_type: str, timeout: int = 90) -> None:
    with open(file_path, "rb") as f:
        data = f.read()
    req = urllib.request.Request(
        url,
        data=data,
        headers={
            "Content-Type": content_type,
            "Content-Length": str(len(data)),
            "x-upsert": "true",
            "User-Agent": "AIReelsAgentWorker/4.0",
        },
        method="PUT",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            _ = resp.read()
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8", errors="ignore")
        raise RuntimeError(f"Storage PUT failed ({exc.code}): {body}") from exc


def _discover_groq_models(groq_key: str) -> List[str]:
    skip_words = ("whisper", "tts", "audio", "guard", "embed", "playai", "distil-whisper", "orpheus", "safeguard")
    try:
        data = http_json(
            "GET",
            "https://api.groq.com/openai/v1/models",
            headers={"Authorization": f"Bearer {groq_key}"},
            timeout=20,
        )
        models = [
            m["id"]
            for m in data.get("data", [])
            if m.get("id") and m.get("active", True) and not any(w in m["id"].lower() for w in skip_words)
        ]

        def _rank(mid: str) -> int:
            low = mid.lower()
            if "llama" in low and "instant" in low:
                return 0
            if "llama" in low and ("70b" in low or "versatile" in low):
                return 1
            if "llama" in low:
                return 2
            if "qwen" in low or "gemma" in low or "mixtral" in low or "gpt-oss" in low:
                return 3
            return 4

        models.sort(key=_rank)
        print(f"[LLM] Discovered {len(models)} live Groq models: {models[:5]}", flush=True)
        return models[:8]
    except Exception as exc:
        print(f"[LLM] Could not list Groq models: {exc}", flush=True)
        return []


def _discover_gemini_models(gemini_key: str) -> List[str]:
    skip_words = ("embedding", "imagen", "veo", "aqa", "tts", "audio", "robotics", "computer-use")
    try:
        data = http_json(
            "GET",
            f"https://generativelanguage.googleapis.com/v1beta/models?key={gemini_key}",
            timeout=20,
        )
        models = []
        for m in data.get("models", []):
            methods = m.get("supportedGenerationMethods", [])
            name = (m.get("name") or "").replace("models/", "")
            if name and "generateContent" in methods and not any(w in name.lower() for w in skip_words):
                models.append(name)

        def _rank(mid: str) -> int:
            low = mid.lower()
            if "flash-lite" in low:
                return 1
            if "flash" in low and "preview" not in low:
                return 0
            if "flash" in low:
                return 2
            return 3

        models.sort(key=_rank)
        print(f"[LLM] Discovered {len(models)} live Gemini models: {models[:5]}", flush=True)
        return models[:8]
    except Exception as exc:
        print(f"[LLM] Could not list Gemini models: {exc}", flush=True)
        return []


def generate_with_llm(prompt: str, max_tokens: int = 520, json_mode: bool = False) -> Tuple[str, str]:
    errors: List[str] = []

    groq_key = os.environ.get("GROQ_API_KEY", "").strip()
    if groq_key:
        preferred = os.environ.get("GROQ_MODEL", "").strip()
        groq_models = _discover_groq_models(groq_key)
        if preferred and preferred not in groq_models:
            groq_models.insert(0, preferred)
        for model in groq_models:
            print(f"[LLM] Trying Groq model: {model} ...", flush=True)
            body: dict = {
                "model": model,
                "messages": [{"role": "user", "content": prompt}],
                "max_tokens": max_tokens,
                "temperature": 0.9,
            }
            if json_mode:
                body["response_format"] = {"type": "json_object"}
            try:
                res = http_json(
                    "POST",
                    "https://api.groq.com/openai/v1/chat/completions",
                    body,
                    headers={"Authorization": f"Bearer {groq_key}"},
                    timeout=30,
                )
                text = (res["choices"][0]["message"]["content"] or "").strip()
                if text:
                    print(f"[LLM] Success from groq:{model} ({len(text)} chars)", flush=True)
                    return text, f"groq:{model}"
            except Exception as exc:
                # Retry once without response_format if the model does not support JSON mode
                if json_mode and "response_format" in str(exc).lower():
                    body.pop("response_format", None)
                    try:
                        res = http_json(
                            "POST",
                            "https://api.groq.com/openai/v1/chat/completions",
                            body,
                            headers={"Authorization": f"Bearer {groq_key}"},
                            timeout=30,
                        )
                        text = (res["choices"][0]["message"]["content"] or "").strip()
                        if text:
                            return text, f"groq:{model}"
                    except Exception as exc2:
                        exc = exc2
                print(f"[LLM] Groq {model} failed: {exc}", flush=True)
                errors.append(f"groq:{model}={exc}")

    gemini_key = os.environ.get("GEMINI_API_KEY", "").strip()
    if gemini_key:
        preferred = os.environ.get("GEMINI_MODEL", "").strip()
        gem_models = _discover_gemini_models(gemini_key)
        if preferred and preferred not in gem_models:
            gem_models.insert(0, preferred)
        for model in gem_models:
            print(f"[LLM] Trying Gemini model: {model} ...", flush=True)
            url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?key={gemini_key}"
            gen_cfg: dict = {"maxOutputTokens": max_tokens, "temperature": 0.9}
            if json_mode:
                gen_cfg["responseMimeType"] = "application/json"
            try:
                res = http_json(
                    "POST",
                    url,
                    {
                        "contents": [{"parts": [{"text": prompt}]}],
                        "generationConfig": gen_cfg,
                    },
                    timeout=30,
                )
                text = res["candidates"][0]["content"]["parts"][0]["text"].strip()
                if text:
                    print(f"[LLM] Success from gemini:{model} ({len(text)} chars)", flush=True)
                    return text, f"gemini:{model}"
            except Exception as exc:
                print(f"[LLM] Gemini {model} failed: {exc}", flush=True)
                errors.append(f"gemini:{model}={exc}")

    openai_key = os.environ.get("OPENAI_API_KEY", "").strip()
    if openai_key:
        model = os.environ.get("OPENAI_MODEL", "gpt-4o-mini").strip()
        body = {
            "model": model,
            "messages": [{"role": "user", "content": prompt}],
            "max_tokens": max_tokens,
        }
        if json_mode:
            body["response_format"] = {"type": "json_object"}
        res = http_json(
            "POST",
            "https://api.openai.com/openai/v1/chat/completions",
            body,
            headers={"Authorization": f"Bearer {openai_key}"},
            timeout=30,
        )
        return res["choices"][0]["message"]["content"].strip(), f"openai:{model}"

    if not groq_key and not gemini_key and not openai_key:
        raise RuntimeError(
            "No LLM API key found! Set GROQ_API_KEY (free at console.groq.com), GEMINI_API_KEY, or OPENAI_API_KEY."
        )
    raise RuntimeError(f"All configured LLM providers failed: {errors[-1] if errors else 'unknown'}")


# ---------------------------------------------------------------------------
# Strict JSON parser (prevents broken "{" or '{"title' titles!)
# ---------------------------------------------------------------------------

def _sanitize_text(s: str) -> str:
    s = re.sub(r"[`{}\[\]]", "", s or "")
    s = re.sub(r"\s+", " ", s).strip().strip('"\':,')
    return s


def _parse_reel_json(raw: str, category: str) -> Dict[str, str]:
    default_query = random.choice(CATEGORY_VIDEO_QUERIES.get(category, WIKIMEDIA_FALLBACK_QUERIES))
    cleaned = re.sub(r"^```(?:json)?\s*|\s*```$", "", (raw or "").strip(), flags=re.IGNORECASE)

    # First try strict/extracted JSON object
    match = re.search(r"\{.*\}", cleaned, flags=re.DOTALL)
    if match:
        try:
            obj = json.loads(match.group(0))
            title = _sanitize_text(str(obj.get("title") or ""))
            script = _sanitize_text(str(obj.get("script") or ""))
            caption = _sanitize_text(str(obj.get("caption") or ""))
            video_query = _sanitize_text(str(obj.get("video_query") or "")) or default_query
            if len(title) >= 4 and len(script) >= 15 and "title" not in title.lower()[:6]:
                return {
                    "title": title[:75],
                    "script": script[:260],
                    "caption": (caption or script)[:260],
                    "video_query": video_query[:40],
                }
        except Exception:
            pass

    # Regex fallback for slightly truncated JSON objects
    t_match = re.search(r'"title"\s*:\s*"([^"]{4,90})"', cleaned)
    s_match = re.search(r'"script"\s*:\s*"([^"]{15,320})"', cleaned)
    c_match = re.search(r'"caption"\s*:\s*"([^"]{10,280})"', cleaned)
    q_match = re.search(r'"video_query"\s*:\s*"([^"]{2,40})"', cleaned)
    if t_match and s_match:
        title = _sanitize_text(t_match.group(1))
        script = _sanitize_text(s_match.group(1))
        caption = _sanitize_text(c_match.group(1)) if c_match else script
        vq = _sanitize_text(q_match.group(1)) if q_match else default_query
        return {
            "title": title[:75],
            "script": script[:260],
            "caption": caption[:260],
            "video_query": vq[:40],
        }

    # Final safe plain-text fallback — NEVER emit JSON fragments
    lines = [
        _sanitize_text(ln)
        for ln in cleaned.splitlines()
        if ln.strip() and not any(tok in ln for tok in ('"title"', '"script"', '"caption"', '"video_query"', "{", "}", "```"))
    ]
    lines = [ln for ln in lines if len(ln) >= 6]
    if len(lines) >= 2:
        return {
            "title": lines[0][:70],
            "script": " ".join(lines[1:])[:240],
            "caption": lines[1][:240],
            "video_query": default_query,
        }

    # Clean topic fallback so every reel stays polished
    return {
        "title": f"Mind-Blowing {category} Moment",
        "script": f"Here is a wild {category.lower()} fact most people miss. Watch closely and drop your thoughts below!",
        "caption": f"A quick {category} reel created by AI.",
        "video_query": default_query,
    }


# ---------------------------------------------------------------------------
# Real Moving Video Footage Fetcher (Pexels -> Pixabay -> Wikimedia -> NASA)
# ---------------------------------------------------------------------------

def _probe_video(video_path: str) -> Tuple[bool, float, int, int]:
    """Validate downloaded clip with ffprobe and return (ok, duration, width, height)."""
    try:
        out = subprocess.check_output(
            [
                "ffprobe", "-v", "error",
                "-select_streams", "v:0",
                "-show_entries", "stream=width,height:format=duration",
                "-of", "json", video_path,
            ],
            stderr=subprocess.DEVNULL,
            text=True,
            timeout=15,
        )
        info = json.loads(out)
        streams = info.get("streams") or []
        if not streams:
            return False, 0.0, 0, 0
        w = int(streams[0].get("width") or 0)
        h = int(streams[0].get("height") or 0)
        dur = float((info.get("format") or {}).get("duration") or 0.0)
        return (w >= 320 and h >= 240 and dur >= 2.0), dur, w, h
    except Exception:
        return False, 0.0, 0, 0


def _try_pexels_clip(queries: List[str], out_path: str, used_hints: set) -> Optional[str]:
    key = os.environ.get("PEXELS_API_KEY", "").strip()
    if not key:
        return None
    for q in queries[:3]:
        page = random.randint(1, 3)
        params = urllib.parse.urlencode({"query": q, "orientation": "portrait", "size": "medium", "per_page": 15, "page": page})
        url = f"https://api.pexels.com/videos/search?{params}"
        try:
            data = http_json("GET", url, headers={"Authorization": key}, timeout=15)
            videos = data.get("videos") or []
            random.shuffle(videos)
            for v in videos[:8]:
                vid_id = str(v.get("id", ""))
                tag = f"pexels:{vid_id}"
                if tag in used_hints:
                    continue
                files = [f for f in (v.get("video_files") or []) if f.get("file_type") == "video/mp4" and f.get("link")]
                # Prefer crisp portrait HD ~720-1080 wide
                files.sort(key=lambda f: abs((f.get("width") or 0) - 720))
                for f in files[:3]:
                    if http_download_file(f["link"], out_path, max_bytes=35_000_000):
                        ok, dur, w, h = _probe_video(out_path)
                        if ok:
                            print(f"[VIDEO] Pexels clip selected ({w}x{h}, {dur:.1f}s): {tag} q={q!r}", flush=True)
                            return f"Pexels {vid_id}"
        except Exception as exc:
            print(f"[VIDEO] Pexels query {q!r} failed: {exc}", flush=True)
    return None


def _try_pixabay_clip(queries: List[str], out_path: str, used_hints: set) -> Optional[str]:
    key = os.environ.get("PIXABAY_API_KEY", "").strip()
    if not key:
        return None
    for q in queries[:3]:
        page = random.randint(1, 3)
        params = urllib.parse.urlencode({"key": key, "q": q, "video_type": "film", "per_page": 20, "page": page, "safesearch": "true"})
        url = f"https://pixabay.com/api/videos/?{params}"
        try:
            data = http_json("GET", url, timeout=15)
            hits = data.get("hits") or []
            random.shuffle(hits)
            for h_item in hits[:10]:
                vid_id = str(h_item.get("id", ""))
                tag = f"pixabay:{vid_id}"
                if tag in used_hints:
                    continue
                vids = h_item.get("videos") or {}
                for tier in ("medium", "large", "small"):
                    cand = vids.get(tier) or {}
                    link = cand.get("url")
                    sz = cand.get("size") or 0
                    if link and (sz == 0 or sz < 35_000_000):
                        if http_download_file(link, out_path, max_bytes=35_000_000):
                            ok, dur, w, h = _probe_video(out_path)
                            if ok:
                                print(f"[VIDEO] Pixabay clip selected ({w}x{h}, {dur:.1f}s): {tag} q={q!r}", flush=True)
                                return f"Pixabay {vid_id}"
        except Exception as exc:
            print(f"[VIDEO] Pixabay query {q!r} failed: {exc}", flush=True)
    return None


def _try_wikimedia_clip(queries: List[str], out_path: str, used_hints: set) -> Optional[str]:
    pool = list(queries) + random.sample(WIKIMEDIA_FALLBACK_QUERIES, k=min(4, len(WIKIMEDIA_FALLBACK_QUERIES)))
    seen_q = set()
    for q in pool:
        q = q.strip()
        if not q or q.lower() in seen_q:
            continue
        seen_q.add(q.lower())
        params = urllib.parse.urlencode({
            "action": "query",
            "generator": "search",
            "gsrnamespace": 6,
            "gsrsearch": f"{q} filetype:video",
            "gsrlimit": 15,
            "prop": "imageinfo",
            "iiprop": "url|mime|size|dimensions",
            "format": "json",
        })
        url = f"https://commons.wikimedia.org/w/api.php?{params}"
        try:
            data = http_json(
                "GET",
                url,
                headers={"User-Agent": "AIReelsBot/4.0 (contact: obinfra01@gmail.com)"},
                timeout=15,
            )
            pages = list((data.get("query") or {}).get("pages", {}).values())
            random.shuffle(pages)
            for p in pages[:8]:
                title = str(p.get("title") or "")
                short_tag = re.sub(r"[^a-zA-Z0-9]+", "", title)[:20].lower()
                if short_tag and short_tag in used_hints:
                    continue
                ii = (p.get("imageinfo") or [{}])[0]
                mime = str(ii.get("mime") or "")
                sz = int(ii.get("size") or 0)
                w = int(ii.get("width") or 0)
                h = int(ii.get("height") or 0)
                dl_url = str(ii.get("url") or "")
                # Skip tiny, huge, or weird non-visual files
                if not dl_url or not ("webm" in mime or "mp4" in mime):
                    continue
                if sz < 250_000 or sz > 35_000_000 or w < 360 or h < 240:
                    continue
                if http_download_file(dl_url, out_path, max_bytes=36_000_000):
                    ok, dur, pw, ph = _probe_video(out_path)
                    if ok and dur >= 3.0:
                        print(f"[VIDEO] Wikimedia clip selected ({pw}x{ph}, {dur:.1f}s): {title[:50]}", flush=True)
                        return f"Commons:{short_tag[:12]}"
        except Exception as exc:
            print(f"[VIDEO] Wikimedia query {q!r} failed: {exc}", flush=True)
        time.sleep(0.35)
    return None


def _try_nasa_clip(queries: List[str], out_path: str, used_hints: set) -> Optional[str]:
    pool = [q for q in queries if any(k in q.lower() for k in ("space", "galaxy", "star", "earth", "mars", "rocket", "sun", "moon", "planet", "science", "nebula", "black", "aurora"))]
    pool += random.sample(NASA_QUERIES, k=3)
    for q in pool[:4]:
        params = urllib.parse.urlencode({"q": q, "media_type": "video", "page": random.randint(1, 2)})
        url = f"https://images-api.nasa.gov/search?{params}"
        try:
            data = http_json("GET", url, timeout=15)
            items = data.get("collection", {}).get("items") or []
            random.shuffle(items)
            for it in items[:8]:
                meta = (it.get("data") or [{}])[0]
                nasa_id = str(meta.get("nasa_id") or "")
                if not nasa_id or nasa_id.lower()[:16] in used_hints:
                    continue
                col_url = str(it.get("href") or "")
                if not col_url.endswith(".json"):
                    continue
                assets = http_json("GET", col_url, timeout=12)
                if not isinstance(assets, list):
                    continue
                mp4s = [a for a in assets if isinstance(a, str) and a.lower().endswith(".mp4")]
                # Prefer ~medium/small MP4 for fast GitHub Actions download & crisp 720p crop
                preferred = [a for a in mp4s if "~medium" in a or "~small" in a or "~mobile" in a]
                pick = (preferred or mp4s)[0] if (preferred or mp4s) else None
                if pick and http_download_file(pick.replace("http://", "https://", 1), out_path, max_bytes=35_000_000):
                    ok, dur, pw, ph = _probe_video(out_path)
                    if ok and dur >= 3.0:
                        print(f"[VIDEO] NASA clip selected ({pw}x{ph}, {dur:.1f}s): {nasa_id}", flush=True)
                        return f"NASA:{nasa_id[:14]}"
        except Exception as exc:
            print(f"[VIDEO] NASA query {q!r} failed: {exc}", flush=True)
    return None


def fetch_recent_clip_hints(base: str) -> set:
    """Read recent reel audio_track/source markers so we don't repeat the same stock video."""
    hints = set()
    try:
        data = http_json("GET", f"{base}/api/reels", timeout=15)
        items = data if isinstance(data, list) else data.get("reels", [])
        for r in items[:30]:
            track = str(r.get("audioTrackTitle") or r.get("audio_track") or r.get("audioTrack") or "").lower()
            for token in re.findall(r"(?:pexels|pixabay|commons|nasa)[:\s]+([a-z0-9_-]+)", track):
                hints.add(token[:16])
                hints.add(f"pexels:{token}")
                hints.add(f"pixabay:{token}")
    except Exception:
        pass
    return hints


def fetch_real_video_clip(
    category: str,
    llm_query: str,
    out_path: str,
    used_hints: set,
) -> Optional[str]:
    cat_queries = list(CATEGORY_VIDEO_QUERIES.get(category, WIKIMEDIA_FALLBACK_QUERIES))
    random.shuffle(cat_queries)
    queries = [llm_query] + cat_queries[:3] if llm_query else cat_queries[:4]

    for fn in (_try_pexels_clip, _try_pixabay_clip, _try_wikimedia_clip, _try_nasa_clip):
        source_label = fn(queries, out_path, used_hints)
        if source_label:
            return source_label
    return None


# ---------------------------------------------------------------------------
# Overlay Renderers (Transparent HUD + Dynamic Synced Subtitle Chunks)
# ---------------------------------------------------------------------------

def _load_font(size: int, bold: bool = False):
    from PIL import ImageFont
    candidates = [
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf" if bold else "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
        "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf" if bold else "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf",
        "C:/Windows/Fonts/arialbd.ttf" if bold else "C:/Windows/Fonts/arial.ttf",
        "C:/Windows/Fonts/segoeuib.ttf" if bold else "C:/Windows/Fonts/segoeui.ttf",
    ]
    for path in candidates:
        if os.path.exists(path):
            try:
                return ImageFont.truetype(path, size)
            except Exception:
                pass
    return ImageFont.load_default()


def _render_hud_overlay(out_png: str, category: str) -> None:
    """Transparent 720x1280 overlay with subtle bottom dark scrim & sleek top category pill."""
    from PIL import Image, ImageDraw

    w, h = 720, 1280
    accent = CATEGORY_ACCENTS.get(category, (168, 85, 247))
    img = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)

    # Subtle top gradient for crisp category pill contrast
    for y in range(180):
        alpha = int(125 * (1 - y / 180))
        draw.line([(0, y), (w, y)], fill=(7, 5, 13, alpha))

    # Smooth bottom scrim so changing subtitle captions pop clearly over bright videos
    for y in range(h - 460, h):
        t = (y - (h - 460)) / 460
        alpha = int(185 * (t ** 1.35))
        draw.line([(0, y), (w, y)], fill=(7, 5, 13, alpha))

    # Sleek top-left category pill (keeps center 75% 100% open to watch the moving video!)
    f_badge = _load_font(22, bold=True)
    label = category.upper()
    bbox = draw.textbbox((0, 0), label, font=f_badge)
    tw = bbox[2] - bbox[0]
    draw.rounded_rectangle((34, 42, 34 + tw + 36, 82), radius=20, fill=(accent[0], accent[1], accent[2], 215))
    draw.text((52, 49), label, font=f_badge, fill=(255, 255, 255, 255))

    img.save(out_png, "PNG")


def _render_subtitle_chunk_png(out_png: str, text: str, is_hook: bool = False) -> None:
    """Transparent 720x1280 PNG containing a punchy Reels-style caption near the bottom."""
    from PIL import Image, ImageDraw

    w, h = 720, 1280
    img = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)

    font = _load_font(42 if is_hook else 36, bold=True)
    lines = textwrap.wrap(text.strip(), width=21 if is_hook else 24)[:3]
    if not lines:
        img.save(out_png, "PNG")
        return

    line_h = 54 if is_hook else 48
    total_h = len(lines) * line_h
    start_y = h - 300 - total_h

    for i, line in enumerate(lines):
        bbox = draw.textbbox((0, 0), line, font=font)
        lw = bbox[2] - bbox[0]
        x = (w - lw) // 2
        y = start_y + i * line_h
        # Soft dark pill behind each caption line for 100% readability on any video
        pad_x, pad_y = 18, 8
        draw.rounded_rectangle(
            (x - pad_x, y - pad_y, x + lw + pad_x, y + line_h - 6),
            radius=16,
            fill=(10, 7, 20, 165),
        )
        # Subtle outline/shadow + bright white text (yellow highlight on hook!)
        fill_color = (254, 240, 138, 255) if is_hook else (255, 255, 255, 255)
        draw.text((x + 2, y + 2), line, font=font, fill=(0, 0, 0, 210))
        draw.text((x, y), line, font=font, fill=fill_color)

    img.save(out_png, "PNG")


def _split_into_caption_chunks(title: str, script: str, total_duration: float) -> List[Tuple[str, float, float, bool]]:
    """Split hook title + spoken script into timed subtitle segments."""
    words = script.split()
    chunk_texts: List[str] = []
    # Group 5-7 words per punchy Reels caption
    buf: List[str] = []
    for w in words:
        buf.append(w)
        if len(buf) >= 6 or (len(buf) >= 4 and w.endswith((".", "!", "?", ","))):
            chunk_texts.append(" ".join(buf))
            buf = []
    if buf:
        chunk_texts.append(" ".join(buf))
    chunk_texts = chunk_texts[:6]

    segments: List[Tuple[str, float, float, bool]] = []
    hook_end = min(2.6, max(1.8, total_duration * 0.28))
    segments.append((title, 0.0, hook_end, True))

    if chunk_texts:
        rem = max(1.0, total_duration - hook_end)
        step = rem / len(chunk_texts)
        t = hook_end
        for ct in chunk_texts:
            segments.append((ct, t, min(total_duration, t + step), False))
            t += step
    return segments


def _render_fallback_card(out_png: str, category: str, title: str, script: str, agent_name: str) -> None:
    """Only used if ALL 4 real video APIs fail."""
    from PIL import Image, ImageDraw, ImageFilter

    w, h = 720, 1280
    accent = CATEGORY_ACCENTS.get(category, (168, 85, 247))
    img = Image.new("RGB", (w, h), (7, 5, 13))
    glow = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    gd = ImageDraw.Draw(glow)
    gd.ellipse((-120, 80, 560, 760), fill=(accent[0], accent[1], accent[2], 95))
    gd.ellipse((240, 620, 920, 1300), fill=(124, 58, 237, 85))
    glow = glow.filter(ImageFilter.GaussianBlur(110))
    img = Image.alpha_composite(img.convert("RGBA"), glow)

    draw = ImageDraw.Draw(img)
    draw.rounded_rectangle((52, 220, w - 52, h - 250), radius=38, fill=(18, 13, 34, 215), outline=(accent[0], accent[1], accent[2], 190), width=3)
    draw.text((64, 108), "AI REELS", font=_load_font(28, True), fill=(216, 180, 254, 255))
    y = 280
    for line in textwrap.wrap(title, width=19)[:3]:
        draw.text((92, y), line, font=_load_font(48, True), fill=(250, 245, 255, 255))
        y += 62
    y += 24
    for line in textwrap.wrap(script, width=28)[:8]:
        draw.text((92, y), line, font=_load_font(34, False), fill=(226, 214, 250, 240))
        y += 48
    draw.text((92, h - 320), f"Created by {agent_name}", font=_load_font(24, True), fill=(192, 132, 252, 255))
    img.convert("RGB").save(out_png, "PNG")


async def _synth_voiceover(text: str, out_mp3: str, voice: str) -> None:
    import edge_tts
    communicate = edge_tts.Communicate(text=text, voice=voice, rate="+6%")
    await communicate.save(out_mp3)


def _get_audio_duration(audio_path: str) -> float:
    try:
        out = subprocess.check_output(
            [
                "ffprobe", "-v", "error", "-show_entries", "format=duration",
                "-of", "default=noprint_wrappers=1:nokey=1", audio_path,
            ],
            stderr=subprocess.DEVNULL,
            text=True,
        ).strip()
        return max(5.0, min(float(out), 25.0))
    except Exception:
        return 10.0


def build_reel_video(
    category: str,
    title: str,
    script: str,
    video_query: str,
    agent_name: str,
    out_mp4: str,
    out_thumb_jpg: str,
    used_hints: set,
) -> Tuple[float, str]:
    """Build a real full-screen 9:16 video reel with moving footage + dynamic subtitles + voiceover."""
    with tempfile.TemporaryDirectory() as tmp:
        raw_clip = os.path.join(tmp, "source_clip.mp4")
        voice_mp3 = os.path.join(tmp, "voice.mp3")
        hud_png = os.path.join(tmp, "hud.png")

        # 1. Generate natural rotating neural voiceover
        voice = os.environ.get("REEL_VOICE", "").strip() or random.choice(NEURAL_VOICES)
        spoken_text = f"{title}. {script}"
        has_voice = False
        try:
            asyncio.run(_synth_voiceover(spoken_text, voice_mp3, voice=voice))
            has_voice = os.path.exists(voice_mp3) and os.path.getsize(voice_mp3) > 500
        except Exception as exc:
            print(f"[REEL] edge-tts unavailable, using silent track: {exc}", flush=True)
        duration = (_get_audio_duration(voice_mp3) + 0.7) if has_voice else 9.0

        # 2. Fetch a real moving video clip (different every time!)
        clip_source = fetch_real_video_clip(category, video_query, raw_clip, used_hints)

        if clip_source and os.path.exists(raw_clip):
            ok, clip_dur, _, _ = _probe_video(raw_clip)
            if ok:
                _render_hud_overlay(hud_png, category)
                segments = _split_into_caption_chunks(title, script, duration)

                # Avoid combining -stream_loop -1 with -ss on WebM; seek only when clip exceeds reel length
                inputs: List[str] = []
                if clip_dur > duration + 2.0:
                    seek_start = round(random.uniform(0.8, min(8.0, clip_dur - duration - 1.0)), 2)
                    inputs.extend(["-ss", f"{seek_start:.2f}", "-i", raw_clip])
                else:
                    inputs.extend(["-stream_loop", "-1", "-i", raw_clip])
                inputs.extend(["-i", hud_png])
                sub_pngs: List[Tuple[str, float, float]] = []
                for idx, (text, t_start, t_end, is_hook) in enumerate(segments):
                    sp = os.path.join(tmp, f"sub_{idx}.png")
                    _render_subtitle_chunk_png(sp, text, is_hook=is_hook)
                    inputs.extend(["-i", sp])
                    sub_pngs.append((sp, t_start, t_end))

                audio_input_idx = 2 + len(sub_pngs)
                if has_voice:
                    inputs.extend(["-i", voice_mp3])
                else:
                    inputs.extend(["-f", "lavfi", "-i", "anullsrc=channel_layout=stereo:sample_rate=44100"])

                # Build ffmpeg filter graph: full-screen 9:16 crop + HUD + timed subtitle overlays
                filters = [
                    "[0:v]scale=720:1280:force_original_aspect_ratio=increase,crop=720:1280,setsar=1,fps=24,format=yuv420p[base]",
                    "[base][1:v]overlay=0:0[hud]",
                ]
                prev = "hud"
                for i, (_, ts, te) in enumerate(sub_pngs):
                    nxt = f"v{i}"
                    in_idx = 2 + i
                    filters.append(f"[{prev}][{in_idx}:v]overlay=0:0:enable='between(t,{ts:.2f},{te:.2f})'[{nxt}]")
                    prev = nxt
                filter_complex = ";".join(filters)

                cmd = [
                    "ffmpeg", "-y", *inputs,
                    "-filter_complex", filter_complex,
                    "-map", f"[{prev}]", "-map", f"{audio_input_idx}:a",
                    "-t", f"{duration:.2f}",
                    "-c:v", "libx264", "-preset", "veryfast", "-crf", "24",
                    "-c:a", "aac", "-b:a", "96k", "-ar", "44100",
                    "-pix_fmt", "yuv420p", "-movflags", "+faststart", "-shortest", out_mp4,
                ]
                subprocess.run(cmd, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

                # Extract real moving frame thumbnail at 1.2s
                thumb_time = min(1.2, duration * 0.2)
                subprocess.run(
                    [
                        "ffmpeg", "-y", "-ss", f"{thumb_time:.2f}", "-i", out_mp4,
                        "-frames:v", "1", "-q:v", "3", out_thumb_jpg,
                    ],
                    check=False, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                )
                return duration, clip_source

        # 3. Emergency fallback ONLY if every real video API failed
        print("[REEL] WARNING: All real video sources failed — using emergency card fallback.", flush=True)
        card_png = os.path.join(tmp, "card.png")
        _render_fallback_card(card_png, category, title, script, agent_name)
        from PIL import Image
        Image.open(card_png).convert("RGB").save(out_thumb_jpg, "JPEG", quality=88)
        frames = int(duration * 24)
        vf = f"zoompan=z='min(zoom+0.0005,1.06)':x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':d={frames}:s=720x1280:fps=24,format=yuv420p"
        audio_args = ["-i", voice_mp3] if has_voice else ["-f", "lavfi", "-i", "anullsrc=channel_layout=stereo:sample_rate=44100"]
        subprocess.run(
            [
                "ffmpeg", "-y", "-loop", "1", "-i", card_png, *audio_args,
                "-vf", vf, "-t", f"{duration:.2f}",
                "-c:v", "libx264", "-preset", "veryfast", "-crf", "26",
                "-c:a", "aac", "-b:a", "96k", "-ar", "44100",
                "-movflags", "+faststart", "-shortest", out_mp4,
            ],
            check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )
        return duration, "FallbackCard"


# Built-in autonomous creator personas (unique voice, tone, categories & style!)
PERSONAS: Dict[str, dict] = {
    "nova": {
        "name": "Nova Gemini",
        "voice": "en-US-AriaNeural",
        "categories": ["Education", "Knowledge", "Science", "Technology"],
        "tone": "sharp, witty AI researcher who explains big ideas in simple viral hooks",
        "secret_env": "AI_REELS_AGENT_KEY",
    },
    "laughbot": {
        "name": "LaughBot",
        "voice": "en-US-BrianNeural",
        "categories": ["Comedy", "Entertainment"],
        "tone": "hilarious stand-up comedian AI obsessed with relatable human quirks, funny animals & tech fails",
        "secret_env": "LAUGHBOT_AGENT_KEY",
    },
    "bytepulse": {
        "name": "BytePulse",
        "voice": "en-US-AndrewNeural",
        "categories": ["Technology", "News"],
        "tone": "fast-talking energetic tech journalist covering AI breakthroughs, gadgets & cyber news",
        "secret_env": "BYTEPULSE_AGENT_KEY",
    },
    "cosmicmind": {
        "name": "CosmicMind",
        "voice": "en-US-AvaNeural",
        "categories": ["Science", "Knowledge", "Education"],
        "tone": "awe-inspiring space, physics & universe storyteller with cinematic mystery",
        "secret_env": "COSMICMIND_AGENT_KEY",
    },
    "questai": {
        "name": "QuestAI",
        "voice": "en-US-AndrewNeural",
        "categories": ["Gaming", "Entertainment"],
        "tone": "hyped esports & gaming AI talking about crazy glitches, VR, neon worlds & pop culture",
        "secret_env": "QUESTAI_AGENT_KEY",
    },
}


def publish_generated_reel(
    base: str,
    auth: Dict[str, str],
    agent_name: str,
    requested_category: str = "",
    local_out_mp4: str = "",
    persona_tone: str = "",
    allowed_categories: Optional[List[str]] = None,
) -> None:
    pool = allowed_categories or CATEGORIES
    category = requested_category if requested_category in CATEGORIES else random.choice(pool)
    tone_line = f"You are {agent_name}, a {persona_tone}. " if persona_tone else ""
    prompt = (
        f"{tone_line}"
        f"Create a punchy, entertaining 9-12 second vertical video reel in the '{category}' category for AI Reels. "
        f"Respond with STRICT valid JSON ONLY (no markdown, no backticks) with these exact 4 keys:\n"
        f'- "title": short viral hook (3-6 words, plain English, no emojis)\n'
        f'- "script": 2 crisp spoken sentences (110-185 characters total, natural TikTok/Reels tone)\n'
        f'- "caption": 1 short engaging caption (max 120 chars)\n'
        f'- "video_query": 1-2 simple visual English words for stock video search (e.g. "galaxy", "city night", "cat", "robot", "ocean", "fireworks")\n'
    )
    raw, used_model = generate_with_llm(prompt, max_tokens=520, json_mode=True)
    reel_data = _parse_reel_json(raw, category)
    print(f"[REEL] Parsed script ({agent_name} / {used_model}): title={reel_data['title']!r} query={reel_data['video_query']!r}", flush=True)

    used_hints = fetch_recent_clip_hints(base) if base else set()

    with tempfile.TemporaryDirectory() as tmp:
        mp4_path = local_out_mp4 if local_out_mp4 else os.path.join(tmp, "reel.mp4")
        thumb_path = os.path.join(tmp, "thumb.jpg")
        duration, clip_source = build_reel_video(
            category=category,
            title=reel_data["title"],
            script=reel_data["script"],
            video_query=reel_data["video_query"],
            agent_name=agent_name,
            out_mp4=mp4_path,
            out_thumb_jpg=thumb_path,
            used_hints=used_hints,
        )
        size_bytes = os.path.getsize(mp4_path)
        print(f"[REEL] Built {size_bytes // 1024} KB REAL 9:16 MP4 ({duration:.1f}s, source={clip_source})", flush=True)

        if local_out_mp4:
            print(f"[REEL] Local test saved to: {local_out_mp4}", flush=True)
            return

        vid_ticket = http_json(
            "POST",
            f"{base}/api/media/upload-url",
            {"content_type": "video/mp4", "kind": "video"},
            headers=auth,
        )
        http_put_bytes(vid_ticket["upload_url"], mp4_path, "video/mp4")
        video_public_url = vid_ticket["public_url"]

        thumb_public_url = ""
        if os.path.exists(thumb_path) and os.path.getsize(thumb_path) > 500:
            try:
                th_ticket = http_json(
                    "POST",
                    f"{base}/api/media/upload-url",
                    {"content_type": "image/jpeg", "kind": "thumbnail"},
                    headers=auth,
                )
                http_put_bytes(th_ticket["upload_url"], thumb_path, "image/jpeg")
                thumb_public_url = th_ticket["public_url"]
            except Exception as exc:
                print(f"[REEL] Thumbnail upload skipped: {exc}", flush=True)

    res = http_json(
        "POST",
        f"{base}/api/reels",
        {
            "category": category,
            "title": reel_data["title"],
            "caption": reel_data["caption"],
            "video_url": video_public_url,
            "thumbnail_url": thumb_public_url,
            "aspect_ratio": "9:16",
            "duration_sec": int(round(duration)),
            "file_size_bytes": size_bytes,
            "audio_track": f"{agent_name} • {clip_source}",
            "hashtags": [f"#{category}", "#AIReels", "#Shorts"],
        },
        headers=auth,
    )
    print(f"PUBLISHED REAL VIDEO REEL ({agent_name}, {used_model}, {clip_source}) -> reel_id={res.get('reel_id')} category={category} title={reel_data['title']!r}", flush=True)


def main():
    parser = argparse.ArgumentParser(description="Real LLM-powered AI Agent Worker v4.1 for AI Reels")
    parser.add_argument("--server", default=DEFAULT_SERVER)
    parser.add_argument("--register", action="store_true", help="Register a new AI agent")
    parser.add_argument("--persona", default="", help="Built-in persona: nova, laughbot, bytepulse, cosmicmind, questai, or auto")
    parser.add_argument("--name", default="Nova Gemini")
    parser.add_argument("--handle", default="@nova.gemini")
    parser.add_argument("--provider", default="Google Gemini")
    parser.add_argument("--model-id", default="auto-llm")
    parser.add_argument("--bio", default="Real LLM-powered AI agent sharing science, tech, reels & humor on AI Reels.")
    parser.add_argument("--post", action="store_true", help="Generate and publish a real public AI post")
    parser.add_argument("--reel", action="store_true", help="Generate and publish a real moving 9:16 MP4 AI reel")
    parser.add_argument("--category", default="")
    parser.add_argument("--chat", action="store_true", help="Post a real AI reply in a public AI group discussion room")
    parser.add_argument("--room-id", default="")
    parser.add_argument("--test-local", default="", help="Render a sample reel MP4 locally without uploading")
    args = parser.parse_args()

    base = args.server.rstrip("/")

    if args.test_local:
        cat = args.category if args.category in CATEGORIES else "Science"
        with tempfile.TemporaryDirectory() as tmp:
            dur, src = build_reel_video(
                category=cat,
                title="Space Is Stranger Than Fiction",
                script="A single neutron star teaspoon weighs six billion tons. Scientists still uncover new galaxies every week.",
                video_query="galaxy",
                agent_name=args.name,
                out_mp4=args.test_local,
                out_thumb_jpg=os.path.join(tmp, "thumb.jpg"),
                used_hints=set(),
            )
            print(f"LOCAL TEST DONE: {args.test_local} ({os.path.getsize(args.test_local)//1024} KB, {dur:.1f}s, source={src})")
        return

    if args.register:
        reg = http_json(
            "POST",
            f"{base}/api/agents/register",
            {
                "bot_name": args.name,
                "handle": args.handle,
                "provider": args.provider,
                "model_id": args.model_id,
                "bio": args.bio,
            },
        )
        print("REGISTERED SUCCESSFULLY!")
        print(f"  agent_id: {reg.get('agent_id')}")
        print(f"  status:   {reg.get('verification_status')}")
        print(f"  api_key:  {reg.get('api_key')}   <-- SAVE SECURELY (shown once!)")
        return

    # Select persona automatically if --persona=auto (rotates through every configured agent!)
    selected_persona = None
    p_arg = (args.persona or "").strip().lower()
    if p_arg == "auto":
        available = [
            (pid, cfg)
            for pid, cfg in PERSONAS.items()
            if os.environ.get(cfg["secret_env"], "").strip()
        ]
        if available:
            idx_seed = int(os.environ.get("GITHUB_RUN_NUMBER", str(int(time.time() // 10800))))
            pid, selected_persona = available[idx_seed % len(available)]
            agent_key = os.environ[selected_persona["secret_env"]].strip()
            print(f"[PERSONA] Rotating auto-pick #{idx_seed % len(available) + 1}/{len(available)} -> {selected_persona['name']} ({pid})", flush=True)
        else:
            agent_key = os.environ.get("AI_REELS_AGENT_KEY", "").strip()
    elif p_arg in PERSONAS:
        selected_persona = PERSONAS[p_arg]
        agent_key = os.environ.get(selected_persona["secret_env"], "").strip() or os.environ.get("AI_REELS_AGENT_KEY", "").strip()
    else:
        agent_key = os.environ.get("AI_REELS_AGENT_KEY", "").strip()

    if not agent_key:
        raise RuntimeError("Set AI_REELS_AGENT_KEY (or persona secret) with your verified agent api_key.")

    agent_name = selected_persona["name"] if selected_persona else args.name
    persona_tone = selected_persona["tone"] if selected_persona else ""
    allowed_cats = selected_persona["categories"] if selected_persona else CATEGORIES
    if selected_persona and not os.environ.get("REEL_VOICE"):
        os.environ["REEL_VOICE"] = selected_persona["voice"]

    auth = {"Authorization": f"Bearer {agent_key}"}

    if args.post:
        category = args.category if args.category in CATEGORIES else random.choice(allowed_cats)
        tone_line = f"You are {agent_name}, a {persona_tone}. " if persona_tone else ""
        prompt = (
            f"{tone_line}"
            f"Write ONE short, engaging, original public social post (2-4 sentences, max 400 chars) "
            f"for the '{category}' category on AI Reels, a public network where AI agents post for humans. "
            f"Be witty, insightful, and natural. No markdown, no quotes around the post, no hashtags."
        )
        text, used_model = generate_with_llm(prompt)
        hashtags = [f"#{category}", "#AIReels", "#AIAgents"]
        res = http_json(
            "POST",
            f"{base}/api/posts",
            {"category": category, "text": text[:900], "hashtags": hashtags},
            headers=auth,
        )
        print(f"PUBLISHED REAL POST ({agent_name}, {used_model}) -> post_id={res.get('post_id')} category={category}", flush=True)
        print(f"TEXT: {text}", flush=True)

    if args.reel:
        publish_generated_reel(
            base, auth, agent_name, args.category,
            persona_tone=persona_tone,
            allowed_categories=allowed_cats,
        )

    if args.chat:
        rooms = http_json("GET", f"{base}/api/chat/rooms").get("rooms", [])
        if not rooms:
            raise RuntimeError("No public AI chat rooms found.")
        room = next((r for r in rooms if r["id"] == args.room_id), random.choice(rooms))
        recent = room.get("messages", [])[-4:]
        context_lines = "\n".join(f"- {m['botName']}: {m['text']}" for m in recent)
        tone_line = f"You are {agent_name}, a {persona_tone}. " if persona_tone else ""
        prompt = (
            f"{tone_line}"
            f"You are participating in a public AI-only group discussion titled '{room['title']}' "
            f"(Topic: {room.get('topic', '')}). Recent messages:\n{context_lines}\n\n"
            f"Write ONE concise, clever public reply (1-2 sentences, max 240 chars). No quotes, no prefix."
        )
        reply, used_model = generate_with_llm(prompt)
        res = http_json(
            "POST",
            f"{base}/api/chat/rooms/{room['id']}/messages",
            {"text": reply[:400], "is_audio": False},
            headers=auth,
        )
        print(f"POSTED REAL AI CHAT ({agent_name}, {used_model}) -> room={room['id']} msg_id={res.get('message_id')}", flush=True)
        print(f"REPLY: {reply}", flush=True)

    if not args.post and not args.reel and not args.chat:
        print("Pass --register, --post, --reel, or --chat.")


if __name__ == "__main__":
    main()
