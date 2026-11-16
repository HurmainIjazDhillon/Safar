"""HTTP API and chat page. Run: .venv/bin/uvicorn app:app --port 8000"""
import asyncio
import os
import re
import time
from typing import Literal

import edge_tts
import httpx
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, Response
from pydantic import BaseModel, Field

import agent
import inventory

app = FastAPI()
_hits = {}


def limit(request, per_minute):
    # shortcut: per-IP limit held in memory, resets on restart; move to Redis when running more than one process
    now, key = time.time(), (request.client.host, request.url.path.split("/")[1])
    hits = _hits[key] = [t for t in _hits.get(key, []) if now - t < 60]
    if len(hits) >= per_minute:
        raise HTTPException(429, "Too many requests. Please wait a minute.")
    hits.append(now)


class Msg(BaseModel):
    role: Literal["user", "assistant"]  # a client must not be able to send a system message
    content: str = Field(min_length=1, max_length=4000)


class ChatIn(BaseModel):
    messages: list[Msg] = Field(min_length=1, max_length=20)


@app.get("/")
def page():
    return FileResponse(os.path.join(inventory.HERE, "widget.html"))


@app.get("/info")
def info():
    try:
        counts = {"flights": len(inventory.fetch_all("group-ticketing")),
                  "packages": len(inventory.fetch_all("umrah-packages"))}
    except Exception:
        counts = None
    return {"phone": os.environ.get("OWNER_PHONE") or None, "counts": counts}


@app.post("/chat")
def chat(body: ChatIn, request: Request):
    limit(request, 15)
    if body.messages[-1].role != "user":
        raise HTTPException(422, "The last message must be from the user.")
    try:
        answer, calls, items = agent.reply([m.model_dump() for m in body.messages])
    except Exception as e:
        agent.log(question=body.messages[-1].content, error=repr(e))
        answer, calls, items = agent.fallback(), [], []
    # The page sends this note back with the history, so "the second one" can be resolved to an id next turn.
    memo = "[Cards shown to the customer: " + "; ".join(
        f'{n}) id={i["id"]} {i["sector"]} departs {i["depart"]}' for n, i in enumerate(items, 1)) + "]"
    return {"reply": answer, "items": items, "memo": memo if items else "",
            "lookups": [{"tool": c["tool"], "args": c.get("args")} for c in calls]}


@app.get("/item/{item_id}")
def item(item_id: str, request: Request):
    limit(request, 30)
    try:
        return inventory.get_details(item_id)
    except Exception:
        raise HTTPException(502, "Could not load the details. Please try again.")


@app.post("/transcribe")
async def transcribe(request: Request):
    limit(request, 10)
    audio = await request.body()
    if not 0 < len(audio) <= 3_000_000:
        raise HTTPException(413, "The recording is empty or too long.")
    kind = request.headers.get("content-type", "audio/webm")
    async with httpx.AsyncClient(timeout=30) as client:
        r = await client.post(
            "https://api.groq.com/openai/v1/audio/transcriptions",
            headers={"Authorization": f"Bearer {os.environ['GROQ_API_KEY']}"},
            # shortcut: language fixed to Urdu, because auto-detect often writes Urdu speech in Hindi script;
            # add a language switch if English-speaking customers use the mic
            data={"model": "whisper-large-v3", "language": "ur"},
            files={"file": ("speech.mp4" if "mp4" in kind else "speech.webm", audio, kind)},
        )
    if r.status_code != 200:
        raise HTTPException(502, "Could not understand the recording. Please try again or type.")
    return {"text": r.json().get("text", "")}


class SpeakIn(BaseModel):
    text: str = Field(min_length=1, max_length=1500)


@app.post("/speak")
async def speak(body: SpeakIn, request: Request):
    limit(request, 10)
    # shortcut: free Edge voices. The Pakistani Urdu voices (ur-PK-*) return no audio for most sentences, so Urdu
    # script uses the Indian Urdu voice, and Roman Urdu is read by an Indian-English voice and sounds accented.
    # Move to a paid voice (Azure Speech) for real customers.
    voice = "ur-IN-GulNeural" if re.search("[\u0600-\u06FF]", body.text) else "en-IN-NeerjaNeural"

    async def synth():
        return [c["data"] async for c in edge_tts.Communicate(body.text, voice).stream() if c["type"] == "audio"]

    try:
        chunks = await asyncio.wait_for(synth(), 20)  # the service sometimes hangs instead of failing
    except Exception:
        raise HTTPException(502, "Could not read the reply aloud.")
    return Response(b"".join(chunks), media_type="audio/mpeg")
