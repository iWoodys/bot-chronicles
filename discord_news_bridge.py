import os
import time
from datetime import datetime

import requests
from fastapi import FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware


DISCORD_API_BASE = "https://discord.com/api/v10"
DISCORD_BOT_TOKEN = os.getenv("DISCORD_BOT_TOKEN", "").strip()
DEFAULT_CHANNELS = [c.strip() for c in os.getenv("DISCORD_NEWS_CHANNELS", "").split(",") if c.strip()]
CACHE_TTL_SECONDS = max(5, int(os.getenv("NEWS_CACHE_TTL_SECONDS", "20")))

app = FastAPI(title="Discord News Bridge", version="1.0.0")
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=False,
    allow_methods=["GET"],
    allow_headers=["*"],
)

_cache = {}


def parse_date(value):
    if not value:
        return "", ""
    try:
        dt = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        return dt.strftime("%Y-%m-%d %H:%M"), dt.isoformat()
    except Exception:
        return str(value), str(value)


def discord_headers():
    if not DISCORD_BOT_TOKEN:
        raise HTTPException(status_code=500, detail="DISCORD_BOT_TOKEN no configurado")
    return {"Authorization": f"Bot {DISCORD_BOT_TOKEN}"}


def fetch_channel_name(channel_id):
    response = requests.get(
        f"{DISCORD_API_BASE}/channels/{channel_id}",
        headers=discord_headers(),
        timeout=12,
    )
    response.raise_for_status()
    data = response.json()
    return data.get("name", f"canal-{channel_id}")


def fetch_channel_messages(channel_id, limit):
    response = requests.get(
        f"{DISCORD_API_BASE}/channels/{channel_id}/messages",
        headers=discord_headers(),
        params={"limit": max(1, min(20, int(limit)))},
        timeout=12,
    )
    response.raise_for_status()
    data = response.json()
    return data if isinstance(data, list) else []


def normalize_message_item(channel_name, message):
    content = str(message.get("content", "")).strip()
    attachments = message.get("attachments", []) if isinstance(message.get("attachments"), list) else []
    if not content and attachments:
        first = attachments[0]
        content = first.get("url") or first.get("proxy_url") or ""

    author_obj = message.get("author", {}) if isinstance(message.get("author"), dict) else {}
    author_name = str(author_obj.get("global_name") or author_obj.get("username") or "Discord").strip()
    date_text, sort_date = parse_date(message.get("timestamp"))

    return {
        "title": f"#{channel_name}",
        "channel_name": channel_name,
        "author": author_name,
        "author_name": author_name,
        "date": date_text,
        "created_at": sort_date,
        "content": content,
        "message_id": str(message.get("id", "")),
    }


def load_news_items(channel_ids, per_channel_limit):
    items = []
    for channel_id in channel_ids:
        channel_name = fetch_channel_name(channel_id)
        messages = fetch_channel_messages(channel_id, per_channel_limit)
        for msg in messages:
            if not isinstance(msg, dict):
                continue
            if msg.get("type") not in (0, 19, 21):
                continue
            item = normalize_message_item(channel_name, msg)
            if item["content"]:
                items.append(item)
    items.sort(key=lambda x: x.get("created_at", ""), reverse=True)
    return items


def cache_key(channel_ids, limit):
    return f"{','.join(channel_ids)}::{limit}"


def get_cached_news(channel_ids, limit):
    key = cache_key(channel_ids, limit)
    current = time.time()
    cached = _cache.get(key)
    if cached and (current - cached["ts"]) < CACHE_TTL_SECONDS:
        return cached["items"][:limit]

    fresh = load_news_items(channel_ids=channel_ids, per_channel_limit=limit)
    _cache[key] = {"ts": current, "items": fresh}
    return fresh[:limit]


@app.get("/health")
def health():
    return {"ok": True}


@app.get("/news")
def news(
    limit: int = Query(default=4, ge=1, le=12),
    channels: str = Query(default=""),
):
    channel_ids = [c.strip() for c in channels.split(",") if c.strip()] if channels else DEFAULT_CHANNELS
    if not channel_ids:
        raise HTTPException(status_code=400, detail="No hay canales configurados")

    try:
        items = get_cached_news(channel_ids=channel_ids, limit=limit)
    except HTTPException:
        raise
    except requests.HTTPError as error:
        detail = getattr(error.response, "text", str(error))
        raise HTTPException(status_code=502, detail=f"Discord API error: {detail}") from error
    except Exception as error:
        raise HTTPException(status_code=500, detail=f"Error obteniendo noticias: {error}") from error

    return {"items": items, "count": len(items)}


if __name__ == "__main__":
    import uvicorn

    host = os.getenv("NEWS_API_HOST", "0.0.0.0")
    port = int(os.getenv("NEWS_API_PORT", "8090"))
    uvicorn.run(app, host=host, port=port)
