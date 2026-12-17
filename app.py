"""HTTP API and chat page. Run: .venv/bin/uvicorn app:app --port 8000"""
import asyncio
import json
import os
import re
import secrets
import time
from typing import Annotated, Literal

import edge_tts
import httpx
from fastapi import Depends, FastAPI, HTTPException, Query, Request
from fastapi import Path as PathParam
from fastapi.security import HTTPBasic, HTTPBasicCredentials
from fastapi.responses import FileResponse, Response, StreamingResponse
from pydantic import BaseModel, Field

import agent
import bookings
import inventory

app = FastAPI()
# browsers kept showing an old copy of the page after it changed; this makes them check every time
FRESH = {"Cache-Control": "no-cache"}
_hits = {}


def limit(request, per_minute):
    # shortcut: per-IP limit held in memory, resets on restart; move to Redis when running more than one process
    # counted per route template, so the PDF and the slip upload of one booking have separate limits
    now, key = time.time(), (request.client.host, request.scope["route"].path)
    hits = _hits[key] = [t for t in _hits.get(key, []) if now - t < 60]
    if len(hits) >= per_minute:
        raise HTTPException(429, "Too many requests. Please wait a minute.")
    hits.append(now)


class Msg(BaseModel):
    role: Literal["user", "assistant"]  # a client must not be able to send a system message
    content: str = Field(min_length=1, max_length=4000)
    # ids of the cards shown under an assistant message; only ids, so the browser cannot inject text
    cards: list[Annotated[str, Field(pattern=r"^[0-9a-f]{24}$")]] = Field(default=[], max_length=6)
    booking: str | None = Field(default=None, pattern=r"^SAF-[A-Z2-9]{6}$")  # booking card under this message


class ChatIn(BaseModel):
    messages: list[Msg] = Field(min_length=1, max_length=20)
    # made by the page once per visit, so the history page can group a conversation
    session: str | None = Field(default=None, pattern=r"^[0-9a-f-]{36}$")


@app.get("/")
def page():
    return FileResponse(os.path.join(inventory.HERE, "widget.html"), headers=FRESH)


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
            if m.role == "assistant" and m.booking and body.session:
                # The model must know which booking "yes, correct" refers to, even if its reply left the ID out.
                # Read from the database for this session only, so the browser cannot invent a status.
                try:
                    b = bookings.get(m.booking, body.session)
                    history.append({"role": "system", "content": f"Internal note: booking card shown above, "
                                    f"booking_id={b['id']}, status={b['status']}, total={b['total']}, due_now={b['due_now']}."})
                except (PermissionError, bookings.BookingError):
                    pass
        answer, calls, items, booking = agent.reply(history, body.session)
    except Exception as e:
        agent.log(session=body.session, question=body.messages[-1].content, error=str(e)[:500])
        answer, calls, items, booking = agent.fallback(), [], [], None
    return {"reply": answer, "items": items, "booking": booking, "bank": bookings.bank() if booking else None,
            "lookups": [{"tool": c["tool"], "args": c.get("args")} for c in calls]}


def admin(request: Request, login: HTTPBasicCredentials | None = Depends(HTTPBasic(auto_error=False))):
    """The history holds every customer's questions, so it is never open to the public.

    With ADMIN_PASSWORD set, the browser asks for it (any user name). Without it, only this computer gets in."""
    password = os.environ.get("ADMIN_PASSWORD")
    if password:
        if not (login and secrets.compare_digest(login.password.encode(), password.encode())):
            raise HTTPException(401, "Password required.", headers={"WWW-Authenticate": "Basic"})
    elif request.client.host not in ("127.0.0.1", "::1"):
        raise HTTPException(403, "Set ADMIN_PASSWORD on the server to open the history from another computer.")


@app.get("/history", dependencies=[Depends(admin)])
def history_page():
    return FileResponse(os.path.join(inventory.HERE, "history.html"), headers=FRESH)


@app.get("/history/data", dependencies=[Depends(admin)])
def history_data():
    """Every logged exchange, grouped by session, newest session first."""
    sessions = {}
    if os.path.exists(agent.LOG):
        for line in open(agent.LOG, encoding="utf-8"):
            try:
                row = json.loads(line)
            except ValueError:
                continue  # a half-written line must not take the whole page down
            sessions.setdefault(row.get("session") or "", []).append(row)
    return sorted(({"session": k, "rows": v} for k, v in sessions.items()),
                  key=lambda s: s["rows"][-1].get("ts", ""), reverse=True)


SESSION = Query(pattern=r"^[0-9a-f-]{36}$")
BOOKING_ID = r"^SAF-[A-Z2-9]{6}$"


def _booking_call(fn, *args):
    """Turn booking errors into HTTP answers the page can show."""
    try:
        return fn(*args)
    except PermissionError:
        raise HTTPException(403, "This booking belongs to another chat.")
    except bookings.BookingError as e:
        raise HTTPException(409 if "No booking" not in str(e) else 404, str(e))


@app.get("/bookings/{booking_id}/pdf")
def booking_pdf(request: Request, booking_id: str = PathParam(pattern=BOOKING_ID), session: str = SESSION):
    limit(request, 20)
    b = _booking_call(bookings.get, booking_id, session)
    if b["status"] == "draft":
        raise HTTPException(409, "Confirm the details first.")
    return Response(bookings.pdf(b), media_type="application/pdf",
                    headers={"Content-Disposition": f'attachment; filename="{booking_id}.pdf"'})


@app.post("/bookings/{booking_id}/slip")
async def booking_slip(request: Request, booking_id: str = PathParam(pattern=BOOKING_ID), session: str = SESSION):
    limit(request, 5)
    data = await request.body()
    b = _booking_call(bookings.attach_slip, session, booking_id, data)
    agent.log(session=session, question=f"[payment slip uploaded for {booking_id}]", answer=b["status"], calls=[])
    return bookings.public(b)


@app.post("/bookings/{booking_id}/passport/{index}")
async def booking_passport(request: Request, index: int, booking_id: str = PathParam(pattern=BOOKING_ID),
                           session: str = SESSION):
    """Passport photo or PDF for passenger `index` (from 0); the details are read from it on this computer."""
    limit(request, 10)
    data = await request.body()
    b = await asyncio.to_thread(_booking_call, bookings.add_passport, session, booking_id, index, data)
    return {"booking": bookings.public(b), "bank": bookings.bank()}


class PassportIn(BaseModel):
    passport: str = Field(max_length=20)
    nationality: str = Field(max_length=40)
    dob: str = Field(max_length=10)
    expiry: str = Field(max_length=10)
    name: str | None = Field(default=None, max_length=60)


@app.post("/bookings/{booking_id}/passenger/{index}")
def booking_passenger(body: PassportIn, request: Request, index: int, booking_id: str = PathParam(pattern=BOOKING_ID),
                      session: str = SESSION):
    """Passport details typed in by the agent instead of uploading."""
    limit(request, 20)
    b = _booking_call(bookings.set_passport, session, booking_id, index, body.passport, body.nationality,
                      body.dob, body.expiry, body.name)
    return {"booking": bookings.public(b), "bank": bookings.bank()}


@app.get("/bookings/{booking_id}/passport/{index}", dependencies=[Depends(admin)])
def booking_passport_file(index: int, booking_id: str = PathParam(pattern=BOOKING_ID)):
    path = _booking_call(bookings.passport_path, booking_id, index)
    if not path or not os.path.exists(path):
        raise HTTPException(404, "No passport file for this passenger.")
    return FileResponse(path)


@app.get("/bookings", dependencies=[Depends(admin)])
def bookings_page():
    return FileResponse(os.path.join(inventory.HERE, "bookings.html"), headers=FRESH)


@app.get("/bookings/data", dependencies=[Depends(admin)])
def bookings_data():
    return {"bank": bookings.bank(), "bookings": [bookings.public(b) for b in bookings.list_all()]}


@app.get("/bookings/{booking_id}")
def booking_status(request: Request, booking_id: str = PathParam(pattern=BOOKING_ID), session: str = SESSION):
    """Current state of the chat's own booking, so a reopened chat shows a slip or staff decision made since."""
    limit(request, 30)
    b = _booking_call(bookings.get, booking_id, session)
    return {"booking": bookings.public(b), "bank": bookings.bank()}


@app.get("/bookings/{booking_id}/slip", dependencies=[Depends(admin)])
def booking_slip_file(booking_id: str = PathParam(pattern=BOOKING_ID)):
    path = _booking_call(bookings.slip_path, booking_id)
    if not path or not os.path.exists(path):
        raise HTTPException(404, "No slip uploaded.")
    return FileResponse(path)


@app.get("/bookings/{booking_id}/voucher", dependencies=[Depends(admin)])
def booking_voucher(booking_id: str = PathParam(pattern=BOOKING_ID)):
    b = _booking_call(bookings.get, booking_id)
    return Response(bookings.pdf(b), media_type="application/pdf")


@app.post("/bookings/{booking_id}/confirm", dependencies=[Depends(admin)])
def booking_staff_confirm(booking_id: str = PathParam(pattern=BOOKING_ID)):
    """Staff confirm a draft for the agent (also an expired one); a fresh 2-hour payment window starts."""
    return bookings.public(_booking_call(bookings.confirm, None, booking_id, True))


@app.delete("/bookings/{booking_id}", dependencies=[Depends(admin)])
def booking_delete(booking_id: str = PathParam(pattern=BOOKING_ID)):
    _booking_call(bookings.delete, booking_id)
    return {"deleted": booking_id}


class ReviewIn(BaseModel):
    ok: bool


@app.post("/bookings/{booking_id}/review", dependencies=[Depends(admin)])
def booking_review(body: ReviewIn, booking_id: str = PathParam(pattern=BOOKING_ID)):
    return bookings.public(_booking_call(bookings.review, booking_id, body.ok))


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
