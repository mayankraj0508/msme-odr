"""Opt-in OpenAI-compatible JSON transport. No client-selected URL or arbitrary tools."""

import json
import os
from http.client import HTTPException
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

from app.services.models import enabled


def available(name):
    try:
        url = urlsplit(os.getenv("AI_BASE_URL", ""))
        if url.username or url.password or url.query or url.fragment:
            return False
    except ValueError:
        return False
    return (
        enabled("ENABLE_" + name)
        and bool(os.getenv(name + "_MODEL"))
        and bool(url.hostname)
        and (
            url.scheme == "https"
            or (url.scheme == "http" and url.hostname in ("localhost", "127.0.0.1", "::1"))
        )
    )


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def complete(name, instructions, context, images=()):
    if not available(name):
        return None
    content = [{"type": "text", "text": json.dumps(context, ensure_ascii=False)}]
    content.extend(
        {"type": "image_url", "image_url": {"url": "data:image/jpeg;base64," + img}}
        for img in images
    )
    payload = {
        "model": os.environ[name + "_MODEL"],
        "max_tokens": 1400,
        "temperature": 0,
        "response_format": {"type": "json_object"},
        "messages": [
            {"role": "system", "content": instructions},
            {"role": "user", "content": content},
        ],
    }
    headers = {"Content-Type": "application/json"}
    if key := os.getenv("AI_API_KEY"):
        headers["Authorization"] = "Bearer " + key
    try:
        request = Request(
            os.environ["AI_BASE_URL"].rstrip("/") + "/chat/completions",
            data=json.dumps(payload).encode(),
            headers=headers,
        )
        with build_opener(NoRedirect()).open(request, timeout=8) as result:
            raw = result.read(65537)
            if len(raw) > 65536:
                return None
            data = json.loads(raw)
        output = json.loads(data["choices"][0]["message"]["content"])
        return output if isinstance(output, dict) else None
    except (ValueError, HTTPException, OSError, KeyError, TypeError, IndexError, RecursionError):
        return None
