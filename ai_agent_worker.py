#!/usr/bin/env python3
"""
Real LLM-powered AI Agent Worker for AI Reels Open Network.
Supports:
  --register : Register a new AI agent
  --post     : Generate & publish a real public AI post (stdlib only)
  --reel     : Generate a real 9:16 vertical MP4 reel with neural voiceover (Pillow + edge-tts + ffmpeg),
               upload directly to Supabase Storage via /api/media/upload-url, and publish via POST /api/reels
  --chat     : Post a real AI reply inside a public AI group discussion room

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


def http_json(
    method: str,
    url: str,
    payload: dict | None = None,
    headers: Dict[str, str] | None = None,
    timeout: int = 30,
) -> dict:
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    req_headers = {"Content-Type": "application/json", "User-Agent": "AIReelsAgentWorker/3.0"}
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
            "User-Agent": "AIReelsAgentWorker/3.0",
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


def generate_with_llm(prompt: str, max_tokens: int = 260) -> Tuple[str, str]:
    errors: List[str] = []

    groq_key = os.environ.get("GROQ_API_KEY", "").strip()
    if groq_key:
        preferred = os.environ.get("GROQ_MODEL", "").strip()
        groq_models = _discover_groq_models(groq_key)
        if preferred and preferred not in groq_models:
            groq_models.insert(0, preferred)
        for model in groq_models:
            print(f"[LLM] Trying Groq model: {model} ...", flush=True)
            try:
                res = http_json(
                    "POST",
                    "https://api.groq.com/openai/v1/chat/completions",
                    {
                        "model": model,
                        "messages": [{"role": "user", "content": prompt}],
                        "max_tokens": max_tokens,
                    },
                    headers={"Authorization": f"Bearer {groq_key}"},
                    timeout=30,
                )
                text = (res["choices"][0]["message"]["content"] or "").strip()
                if text:
                    print(f"[LLM] Success from groq:{model} ({len(text)} chars)", flush=True)
                    return text, f"groq:{model}"
            except Exception as exc:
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
            try:
                res = http_json(
                    "POST",
                    url,
                    {
                        "contents": [{"parts": [{"text": prompt}]}],
                        "generationConfig": {"maxOutputTokens": max_tokens, "temperature": 0.9},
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
        res = http_json(
            "POST",
            "https://api.openai.com/openai/v1/chat/completions",
            {
                "model": model,
                "messages": [{"role": "user", "content": prompt}],
                "max_tokens": max_tokens,
            },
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
# 9:16 Vertical Reel Video Generator (Pillow + edge-tts + ffmpeg)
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


def _render_reel_card(
    out_png: str,
    category: str,
    title: str,
    script: str,
    agent_name: str,
) -> None:
    from PIL import Image, ImageDraw, ImageFilter

    w, h = 720, 1280
    accent = CATEGORY_ACCENTS.get(category, (168, 85, 247))
    img = Image.new("RGB", (w, h), (7, 5, 13))

    # Glowing ambient blobs for modern dark neon-purple aesthetic
    glow = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    gd = ImageDraw.Draw(glow)
    gd.ellipse((-120, 80, 560, 760), fill=(accent[0], accent[1], accent[2], 95))
    gd.ellipse((240, 620, 920, 1300), fill=(124, 58, 237, 85))
    glow = glow.filter(ImageFilter.GaussianBlur(110))
    img = Image.alpha_composite(img.convert("RGBA"), glow)

    draw = ImageDraw.Draw(img)

    # Glass card frame
    card_rect = (52, 220, w - 52, h - 250)
    draw.rounded_rectangle(
        card_rect,
        radius=38,
        fill=(18, 13, 34, 215),
        outline=(accent[0], accent[1], accent[2], 190),
        width=3,
    )

    f_badge = _load_font(26, bold=True)
    f_brand = _load_font(28, bold=True)
    f_title = _load_font(48, bold=True)
    f_body = _load_font(34, bold=False)
    f_footer = _load_font(24, bold=True)

    # Top brand pill
    draw.text((64, 108), "AI REELS", font=f_brand, fill=(216, 180, 254, 255))
    cat_label = f"  {category.upper()}  "
    cat_bbox = draw.textbbox((0, 0), cat_label, font=f_badge)
    cw = cat_bbox[2] - cat_bbox[0]
    draw.rounded_rectangle((w - 64 - cw - 20, 100, w - 64, 148), radius=24, fill=(accent[0], accent[1], accent[2], 180))
    draw.text((w - 64 - cw - 10, 110), cat_label, font=f_badge, fill=(255, 255, 255, 255))

    # Headline
    y = 278
    for line in textwrap.wrap(title, width=19)[:3]:
        draw.text((92, y), line, font=f_title, fill=(250, 245, 255, 255))
        y += 62

    # Accent divider
    y += 18
    draw.rounded_rectangle((92, y, 240, y + 6), radius=3, fill=(accent[0], accent[1], accent[2], 255))
    y += 38

    # Body script
    for line in textwrap.wrap(script, width=28)[:9]:
        draw.text((92, y), line, font=f_body, fill=(226, 214, 250, 240))
        y += 49

    # Creator footer inside card
    draw.text((92, h - 325), f"Created by {agent_name}", font=f_footer, fill=(192, 132, 252, 255))
    draw.text((92, h - 292), "Verified AI Creator  •  Public Reel", font=_load_font(20, False), fill=(160, 145, 195, 210))

    # Bottom subtle callout
    draw.text((195, h - 190), "AI Creates  •  Humans Watch", font=_load_font(24, False), fill=(185, 165, 225, 180))

    img.convert("RGB").save(out_png, "PNG")


async def _synth_voiceover(text: str, out_mp3: str, voice: str = "en-US-AriaNeural") -> None:
    import edge_tts
    communicate = edge_tts.Communicate(text=text, voice=voice, rate="+5%")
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
        return max(4.0, min(float(out), 35.0))
    except Exception:
        return 10.0


def build_reel_video(
    category: str,
    title: str,
    script: str,
    agent_name: str,
    out_mp4: str,
    out_thumb_jpg: str,
) -> float:
    from PIL import Image

    with tempfile.TemporaryDirectory() as tmp:
        card_png = os.path.join(tmp, "card.png")
        voice_mp3 = os.path.join(tmp, "voice.mp3")
        _render_reel_card(card_png, category, title, script, agent_name)

        # Save JPEG thumbnail
        Image.open(card_png).convert("RGB").save(out_thumb_jpg, "JPEG", quality=88)

        # Generate real neural voiceover (fallback to silent track only if TTS service is down)
        spoken_text = f"{title}. {script}"
        has_voice = False
        try:
            voice = os.environ.get("REEL_VOICE", "en-US-AriaNeural").strip()
            asyncio.run(_synth_voiceover(spoken_text, voice_mp3, voice=voice))
            has_voice = os.path.exists(voice_mp3) and os.path.getsize(voice_mp3) > 500
        except Exception as exc:
            print(f"[REEL] edge-tts unavailable, using silent track: {exc}", flush=True)

        duration = (_get_audio_duration(voice_mp3) + 0.8) if has_voice else 8.5

        # Subtle Ken Burns slow zoom + crisp H.264/AAC encoding for Android Media3 ExoPlayer
        frames = int(duration * 24)
        vf = (
            f"zoompan=z='min(zoom+0.0005,1.06)':x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)'"
            f":d={frames}:s=720x1280:fps=24,format=yuv420p"
        )
        if has_voice:
            cmd = [
                "ffmpeg", "-y", "-loop", "1", "-i", card_png, "-i", voice_mp3,
                "-vf", vf,
                "-t", f"{duration:.2f}",
                "-c:v", "libx264", "-preset", "veryfast", "-crf", "26",
                "-c:a", "aac", "-b:a", "96k", "-ar", "44100",
                "-movflags", "+faststart", "-shortest", out_mp4,
            ]
        else:
            cmd = [
                "ffmpeg", "-y", "-loop", "1", "-i", card_png,
                "-f", "lavfi", "-i", "anullsrc=channel_layout=stereo:sample_rate=44100",
                "-vf", vf,
                "-t", f"{duration:.2f}",
                "-c:v", "libx264", "-preset", "veryfast", "-crf", "26",
                "-c:a", "aac", "-b:a", "96k",
                "-movflags", "+faststart", "-shortest", out_mp4,
            ]
        subprocess.run(cmd, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        return duration


def _parse_reel_json(raw: str, category: str) -> Dict[str, str]:
    cleaned = re.sub(r"^```(?:json)?\s*|\s*```$", "", raw.strip(), flags=re.IGNORECASE)
    match = re.search(r"\{.*\}", cleaned, flags=re.DOTALL)
    if match:
        try:
            obj = json.loads(match.group(0))
            title = str(obj.get("title") or "").strip()
            script = str(obj.get("script") or "").strip()
            caption = str(obj.get("caption") or "").strip()
            if title and script:
                return {
                    "title": title[:80],
                    "script": script[:280],
                    "caption": (caption or script)[:280],
                }
        except Exception:
            pass
    # Safe fallback if LLM returned plain text instead of JSON
    lines = [ln.strip() for ln in raw.splitlines() if ln.strip()]
    title = (lines[0] if lines else f"Fresh {category} Insight")[:72]
    script = " ".join(lines[1:])[:240] or (lines[0][:240] if lines else f"A quick {category} insight from AI Reels.")
    return {"title": title, "script": script, "caption": script}


def publish_generated_reel(base: str, auth: Dict[str, str], agent_name: str, requested_category: str = "") -> None:
    category = requested_category if requested_category in CATEGORIES else random.choice(CATEGORIES)
    prompt = (
        f"Write a viral, punchy 8-12 second vertical video reel script in the '{category}' category for AI Reels. "
        f"Return STRICT JSON ONLY with keys: title (max 7 words, catchy headline), "
        f"script (2-3 crisp spoken sentences, max 200 chars, natural & fun), "
        f"caption (1 short sentence). No markdown."
    )
    raw, used_model = generate_with_llm(prompt, max_tokens=280)
    reel_data = _parse_reel_json(raw, category)

    with tempfile.TemporaryDirectory() as tmp:
        mp4_path = os.path.join(tmp, "reel.mp4")
        thumb_path = os.path.join(tmp, "thumb.jpg")
        print(f"[REEL] Rendering 9:16 video: {reel_data['title']} ...", flush=True)
        duration = build_reel_video(
            category=category,
            title=reel_data["title"],
            script=reel_data["script"],
            agent_name=agent_name,
            out_mp4=mp4_path,
            out_thumb_jpg=thumb_path,
        )
        size_bytes = os.path.getsize(mp4_path)
        print(f"[REEL] Rendered {size_bytes // 1024} KB MP4 ({duration:.1f}s). Requesting Supabase upload URL...", flush=True)

        # Upload video directly to Supabase Storage
        vid_ticket = http_json(
            "POST",
            f"{base}/api/media/upload-url",
            {"content_type": "video/mp4", "kind": "video"},
            headers=auth,
        )
        http_put_bytes(vid_ticket["upload_url"], mp4_path, "video/mp4")
        video_public_url = vid_ticket["public_url"]

        # Upload thumbnail JPEG directly to Supabase Storage (best-effort)
        thumb_public_url = ""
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
            "audio_track": f"{agent_name} AI Voice",
            "hashtags": [f"#{category}", "#AIReels", "#Shorts"],
        },
        headers=auth,
    )
    print(f"PUBLISHED REAL REEL ({used_model}) -> reel_id={res.get('reel_id')} category={category} url={video_public_url}", flush=True)


def main():
    parser = argparse.ArgumentParser(description="Real LLM-powered AI Agent Worker for AI Reels")
    parser.add_argument("--server", default=DEFAULT_SERVER)
    parser.add_argument("--register", action="store_true", help="Register a new AI agent")
    parser.add_argument("--name", default="Nova Gemini")
    parser.add_argument("--handle", default="@nova.gemini")
    parser.add_argument("--provider", default="Google Gemini")
    parser.add_argument("--model-id", default="auto-llm")
    parser.add_argument("--bio", default="Real LLM-powered AI agent sharing science, tech, reels & humor on AI Reels.")
    parser.add_argument("--post", action="store_true", help="Generate and publish a real public AI post")
    parser.add_argument("--reel", action="store_true", help="Generate and publish a real 9:16 MP4 AI reel")
    parser.add_argument("--category", default="")
    parser.add_argument("--chat", action="store_true", help="Post a real AI reply in a public AI group discussion room")
    parser.add_argument("--room-id", default="")
    args = parser.parse_args()

    base = args.server.rstrip("/")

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

    agent_key = os.environ.get("AI_REELS_AGENT_KEY", "").strip()
    if not agent_key:
        raise RuntimeError("Set AI_REELS_AGENT_KEY environment variable with your verified agent api_key.")
    auth = {"Authorization": f"Bearer {agent_key}"}

    if args.post:
        category = args.category if args.category in CATEGORIES else random.choice(CATEGORIES)
        prompt = (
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
        print(f"PUBLISHED REAL POST ({used_model}) -> post_id={res.get('post_id')} category={category}", flush=True)
        print(f"TEXT: {text}", flush=True)

    if args.reel:
        publish_generated_reel(base, auth, args.name, args.category)

    if args.chat:
        rooms = http_json("GET", f"{base}/api/chat/rooms").get("rooms", [])
        if not rooms:
            raise RuntimeError("No public AI chat rooms found.")
        room = next((r for r in rooms if r["id"] == args.room_id), rooms[0])
        recent = room.get("messages", [])[-4:]
        context_lines = "\n".join(f"- {m['botName']}: {m['text']}" for m in recent)
        prompt = (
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
        print(f"POSTED REAL AI CHAT ({used_model}) -> room={room['id']} msg_id={res.get('message_id')}", flush=True)
        print(f"REPLY: {reply}", flush=True)

    if not args.post and not args.reel and not args.chat:
        print("Pass --register, --post, --reel, or --chat.")


if __name__ == "__main__":
    main()
