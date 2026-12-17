# Stack

Everything Safar Assistant is built on, as of 2026-11-16. Update this file whenever a service, model, library
or endpoint changes.

## At a glance

| Layer | What is used | Cost today |
| --- | --- | --- |
| Language | Python 3.13 (backend), plain JavaScript (page) | Free |
| Web framework | FastAPI 0.163 on Uvicorn 0.54 | Free |
| Inventory data | Abid Air Partner API v1 | Provided by Abid Air |
| Chat model | `openai/gpt-oss-120b` on Groq | Free tier |
| Speech to text | `whisper-large-v3` on Groq | Free tier |
| Text to speech | Microsoft Edge voices through the `edge-tts` library | Free, unofficial |
| Page | One HTML file, no framework, no build step | Free |
| Fonts | Plus Jakarta Sans, IBM Plex Mono, Noto Nastaliq Urdu (Google Fonts) | Free |
| Storage | In-memory inventory cache; `chat_log.jsonl` (one line per exchange); `bookings.db` (SQLite, stdlib) and `uploads/` for booking requests and payment slips | Free |
| PDF | A small text-only PDF writer in `bookings.py` (standard library, built-in Helvetica) | Free |
| Passport reading | Apple Vision text recognition (`scripts/ocr.swift`, compiled with `swiftc`), then the passport's machine-readable zone and check digits in `passports.py`. macOS only, on this computer | Free |
| Hosting | Not deployed. Runs on the developer's computer | Free |
| Source control | Git, private GitHub repo `HurmainIjazDhillon/Safar` | Free |

## How a question flows

1. The page (`widget.html`) sends the conversation to `POST /chat`.
2. `agent.py` sends it to the Groq model with the system prompt and three tools.
3. The model calls a tool. `inventory.py` runs it against Abid Air's inventory and returns compact rows.
4. The model writes a short answer from those rows only.
5. The page shows the answer and draws a card for each row. "Details" on a card calls `GET /item/{id}`
   directly, with no model involved.
6. Every exchange is appended to `chat_log.jsonl`.

Voice adds two steps: the mic recording goes to `POST /transcribe` first, and the answer text goes to
`GET /speak` to be read aloud.

## Backend

**Libraries** (`requirements.txt`, installed in `.venv`):

| Library | Version | Used for |
| --- | --- | --- |
| fastapi | 0.163.1 | HTTP endpoints and request validation |
| uvicorn | 0.54.0 | The server process |
| httpx | 0.28.1 | Calls to Abid Air and Groq |
| edge-tts | 7.3.1 | Read-aloud voices |
| pydantic | 2.14.3 | Comes with FastAPI; validates the chat body |

No Groq or OpenAI SDK is used. Groq is called over its OpenAI-compatible HTTP API with httpx.
No LangChain or LangGraph: the agent is a plain loop of at most five model turns.

**Endpoints** (`app.py`):

| Endpoint | Purpose | Limit per visitor |
| --- | --- | --- |
| `GET /` | Serves the chat page | none |
| `GET /info` | Office phone and live item counts for the header | none |
| `POST /chat` | Question in, answer + cards out | 15 a minute |
| `GET /item/{id}` | Live details of one flight group or package | 30 a minute |
| `GET /history` | Chat history page. Password (`ADMIN_PASSWORD`) or this computer only | none |
| `GET /history/data` | Logged exchanges grouped by session ID, newest first. Same protection | none |
| `GET /bookings/{id}/pdf?session=` | Booking voucher PDF for the chat that made it | 20 a minute |
| `POST /bookings/{id}/passport/{n}?session=` | Passport photo or PDF for passenger n (max 10 MB); returns the details read | 10 a minute |
| `POST /bookings/{id}/passenger/{n}?session=` | Passport details typed in instead | 20 a minute |
| `GET /bookings/{id}/passport/{n}` | Staff view of a passport file. Same protection as History | none |
| `POST /bookings/{id}/slip?session=` | Payment screenshot upload (PNG, JPG or WebP, max 5 MB) | 5 a minute |
| `GET /bookings`, `/bookings/data` | Staff page and its data. Same protection as History | none |
| `GET /bookings/{id}/slip`, `/voucher` | Staff view of the slip and PDF | none |
| `POST /bookings/{id}/review` | Staff verify (`{"ok": true}`) or reject a slip | none |
| `POST /transcribe` | Audio in (max 3 MB), Urdu text out | 10 a minute |
| `GET /speak?text=` | Text in (max 1,500 characters), streamed MP3 out | 10 a minute |

Limits are counted per IP address in memory and reset when the server restarts.

**Configuration** (`.env`, never committed):

| Variable | Meaning |
| --- | --- |
| `ABID_API_KEY` | Abid Air key. Must have the `inventory:read` scope only |
| `GROQ_API_KEY` | Groq key, used for both the chat model and Whisper |
| `GROQ_MODEL` | Chat model id. Default `openai/gpt-oss-120b` |
| `OWNER_PHONE` | Office number for the header's call button |
| `BANK_NAME`, `BANK_TITLE`, `BANK_ACCOUNT` | Account agents pay 50% into. While they say REPLACE, a sample account and "do not pay" are shown |
| `ADMIN_PASSWORD` | Password for `/history`. If empty, the history opens only from the server's own computer |

## Inventory: Abid Air Partner API v1

- Base URL: `https://abidairtravels.com/api/external/v1`
- Auth: `Authorization: Bearer <key>`
- Used: `GET /group-ticketing`, `GET /group-ticketing/{id}`, `GET /umrah-packages`, `GET /umrah-packages/{id}`
- Never used: `POST /availability`, anything under `/bookings`. Phase 1 is read-only.
- API limit: 120 requests a minute. Lists are fetched 100 at a time and cached in memory for 2 minutes;
  single items are always fetched live.
- Size on 2026-11-16: 62 flight groups, 112 Umrah packages.
- The PNR field is removed before any data reaches the model or the page.
- Hotel distance is not a field. It is read from the hotel name, e.g. "(450-M)".

## Chat model

- Provider: Groq, `https://api.groq.com/openai/v1/chat/completions`
- Model: `openai/gpt-oss-120b`, temperature 0, tool calling
- Tools: `search_flights`, `search_packages`, `get_details`, `create_booking`, `confirm_booking`
- Searches filter by origin, destination, dates, price, package length, airline and Makkah hotel distance,
  and sort by price, date or hotel distance in either direction
- Each search returns the 6 best rows plus the total count, to save tokens
- Every optional tool field accepts null, because the model sends null for filters it does not use
- Free-tier limits: about 8,000 tokens a minute (roughly three questions) and 200,000 a day (roughly 40).
  On a short 429 the server waits and retries up to three times; on the daily limit it fails at once
- This Groq account has no Llama models, which is why the PRD's choice was not used
- Planned for real customers: a paid Groq tier, or Claude or GPT (only `agent.py` changes)

## Voice

**Speech to text**

- `whisper-large-v3` on Groq, `/openai/v1/audio/transcriptions`
- Language fixed to Urdu (`ur`), because auto-detect often writes Urdu speech in Hindi script.
  Spoken English is therefore transcribed badly
- A vocabulary hint (cities, months, room types, airline names) is sent with each recording
- In the browser: `MediaRecorder` with echo cancellation and noise suppression. Recording stops by itself
  after 1.5 seconds of silence, or at 30 seconds

**Text to speech**

- `edge-tts`, an unofficial client for the voices in Microsoft Edge. No key, no guarantee
- Urdu script: `ur-IN-GulNeural`, falling back to `ur-IN-SalmanNeural`
- Latin text (English and Roman Urdu): `en-IN-NeerjaNeural`
- The Pakistani voices `ur-PK-UzmaNeural` and `ur-PK-AsadNeural` return no audio for most sentences
- About one request in three failed in testing, so the server tries up to three times and streams the audio
- Planned for real customers: Azure Speech (paid, official, same voices and more)

## Page

- `widget.html`: HTML, CSS and JavaScript in one file. No React, no Tailwind, no bundler
- Icons: inline SVG paths from the Lucide set
- Urdu: each message uses `dir="auto"`; Urdu script is set in Noto Nastaliq Urdu
- Design system: `design-system/safar-assistant/MASTER.md`, generated with the ui-ux-pro-max skill
  (sky blue and orange, Aurora backdrop). Colours are CSS variables at the top of the file; sizes are in rem
- Model text is always inserted as plain text, never as HTML

## Not in the stack yet

| Missing | Planned |
| --- | --- |
| Database | Bookings use SQLite already; move bookings and the chat log to Postgres before hosting |
| Scheduler for inventory sync | Not needed while the 2-minute cache is enough |
| Hosting | Railway or Render |
| Embedding on the agency's site | An iframe of this page, or a small script that injects one |
| Streamed chat replies | Server-sent events from `/chat` |
| Automated end-to-end tests | Only `test_all.py` (offline) exists |
