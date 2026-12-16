"""Opt-in text conversations. No workspace reads, executable tools or client-defined URLs."""
from http.client import HTTPSConnection, HTTPException
import json
import os
import re
from threading import BoundedSemaphore

PROVIDERS = {
    "openai": ("SAID_OPENAI_MODEL", "OPENAI_API_KEY", "api.openai.com", "/v1/responses"),
    "anthropic": ("SAID_ANTHROPIC_MODEL", "ANTHROPIC_API_KEY", "api.anthropic.com", "/v1/messages"),
    "google": ("SAID_GOOGLE_MODEL", "GEMINI_API_KEY", "generativelanguage.googleapis.com",
               "/v1beta/models/{model}:generateContent"),
}
_capacity = BoundedSemaphore(2)


def offered():
    result = {}
    for key, (setting, secret, _, _) in PROVIDERS.items():
        model = os.getenv(setting, "")
        if re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_.-]{0,119}", model) and os.getenv(secret):
            result[key] = model
    return result


def send(data):
    key = data.get("provider")
    if (not isinstance(key, str) or key not in offered() or data.get("model") != offered()[key]
            or data.get("confirm") is not True or set(data) != {"provider","model","confirm","messages"}):
        raise ValueError("Not configured or confirmed")
    messages = data["messages"]
    if (not isinstance(messages, list) or not 1 <= len(messages) <= 9 or not len(messages) % 2
            or any(not isinstance(text, str) or not text.strip() or len(text) > 8192 for text in messages)
            or sum(map(len, messages)) > 24000):
        raise ValueError("Invalid conversation")
    model = data["model"]
    _, secret, host, path = PROVIDERS[key]
    api_key = os.environ[secret]
    headers = {"Content-Type": "application/json"}
    turns = [{"role": "assistant" if i % 2 else "user", "content": text} for i, text in enumerate(messages)]
    if key == "google":
        headers["x-goog-api-key"] = api_key
        body = {"contents": [{"role": "model" if i % 2 else "user", "parts": [{"text": text}]}
                             for i, text in enumerate(messages)]}
    else:
        headers["Authorization"] = "Bearer " + api_key
        if key == "openai":
            body = {"model": model, "input": turns, "store": False}
        else:
            headers["anthropic-version"] = "2026-10-21"
            body = {"model": model, "max_tokens": 2048, "messages": turns}
    if not _capacity.acquire(False):
        raise RuntimeError("Busy")
    try:
        conn = HTTPSConnection(host, timeout=45)
        try:
            conn.request("POST", path.format(model=model), json.dumps(body).encode(), headers)
            reply = conn.getresponse()
            if reply.status != 200:
                raise RuntimeError("Provider unavailable")
            raw = reply.read(1048577)
            if len(raw) > 1048576:
                raise RuntimeError("Reply too large")
            result = json.loads(raw)
        finally:
            conn.close()
        if key == "openai":
            parts = [part for row in result["output"] if row["type"] == "message"
                     for part in row["content"] if part["type"] == "output_text"]
        elif key == "anthropic":
            parts = [part for part in result["content"] if part["type"] == "text"]
        else:
            parts = [part for part in result["candidates"][0]["content"]["parts"]
                     if "text" in part and not part.get("thought")]
        answer = "\n".join(part["text"] for part in parts).strip()
        if not answer or len(answer) > 8192:
            raise RuntimeError("Invalid reply")
        answer.encode()
        return {"text": answer}
    except (HTTPException, OSError, TypeError, IndexError, KeyError, ValueError, AttributeError, RecursionError):
        raise RuntimeError("Provider unavailable") from None
    finally:
        _capacity.release()
