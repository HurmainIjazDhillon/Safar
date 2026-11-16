"""HTTP API and chat page. Run: .venv/bin/uvicorn app:app --port 8000"""
import asyncio
import os
import re
import time
from typing import Annotated, Literal

import edge_tts
import httpx
from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.responses import FileResponse, StreamingResponse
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
    # ids of the cards shown under an assistant message; only ids, so the browser cannot inject text
    cards: list[Annotated[str, Field(pattern=r"^[0-9a-f]{24}$")]] = Field(default=[], max_length=6)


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
        featured = inventory.search_flights()["showing"][:1] + inventory.search_packages()["showing"][:1]
    except Exception:
        counts, featured = None, []
    return {"phone": os.environ.get("OWNER_PHONE") or None, "counts": counts, "featured": featured}


@app.post("/chat")
def chat(body: ChatIn, request: Request):
    limit(request, 15)
    if body.messages[-1].role != "user":
        raise HTTPException(422, "The last message must be from the user.")
    try:
        history = []
        for m in body.messages:
            history.append({"role": m.role, "content": m.content})
            if m.role == "assistant" and m.cards and (note := inventory.card_note(m.cards)):
                # A separate system note, so "the second one" can be resolved to an id. It used to be appended
                # to the assistant's own text, and the model copied it into its next reply.
                history.append({"role": "system", "content": "Internal note, never repeat any of it to the "
                                "customer. Cards shown under the reply above: " + note})
        answer, calls, items = agent.reply(history)
    except Exception as e:
        agent.log(question=body.messages[-1].content, error=repr(e))
        answer, calls, items = agent.fallback(), [], []
    return {"reply": answer, "items": items,
            "lookups": [{"tool": c["tool"], "args": c.get("args")} for c in calls]}


@app.get("/item/{item_id}")
def item(item_id: str, request: Request):
    limit(request, 30)
    try:
        return inventory.get_details(item_id)
    except Exception:
        raise HTTPException(502, "Could not load the details. Please try again.")


HINT = ("عمرہ پیکج، گروپ ٹکٹ، فلائٹ، لاہور، ملتان، اسلام آباد، جدہ، مدینہ، مکہ، ریاض، دمام، ہوٹل، حرم، بکنگ، سیٹیں، "
        "نومبر، دسمبر، جنوری، شیئرڈ، کواڈ، ٹرپل، ڈبل، روپے، ہزار، لاکھ، پی آئی اے، سعودی ایئرلائن")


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
            # the prompt is a vocabulary hint: Whisper spells these words the way they appear here
            data={"model": "whisper-large-v3", "language": "ur", "temperature": "0", "prompt": HINT},
            files={"file": ("speech.mp4" if "mp4" in kind else "speech.webm", audio, kind)},
        )
    if r.status_code != 200:
        raise HTTPException(502, "Could not understand the recording. Please try again or type.")
    return {"text": r.json().get("text", "")}


# shortcut: free Edge voices. The Pakistani Urdu voices (ur-PK-*) return no audio for most sentences, so Urdu script
# uses the Indian Urdu voices, and Roman Urdu is read by an Indian-English voice and sounds accented.
# Move to a paid voice (Azure Speech) for real customers.
VOICES = {True: ["ur-IN-GulNeural", "ur-IN-GulNeural", "ur-IN-SalmanNeural"], False: ["en-IN-NeerjaNeural"] * 3}


@app.get("/speak")
async def speak(request: Request, text: str = Query(min_length=1, max_length=1500)):
    limit(request, 10)
    # The service fails or hangs on about one request in three, so try up to three times before giving up,
    # and stream the audio so playback starts as soon as the first piece arrives.
    for voice in VOICES[bool(re.search("[\u0600-\u06FF]", text))]:
        audio = (c["data"] async for c in edge_tts.Communicate(text, voice).stream() if c["type"] == "audio")
        try:
            first = await asyncio.wait_for(anext(audio), 8)
        except Exception:
            continue

        async def body(first=first, audio=audio):
            yield first
            try:
                async for chunk in audio:
                    yield chunk
            except Exception:
                pass  # the audio just ends early

        return StreamingResponse(body(), media_type="audio/mpeg")
    raise HTTPException(502, "Could not read the reply aloud.")
