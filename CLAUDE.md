# Safar Assistant

An AI enquiry assistant for Abid Air International (group flight tickets and Umrah packages). The users are
travel agents with an Abid Air portal account. They type or speak in Urdu,
Roman Urdu or English, and the assistant answers from Abid Air's live inventory API. It never calls a write endpoint on Abid Air: bookings made in the chat are **Safar booking requests**,
stored locally, which staff turn into real Abid Air bookings after verifying the payment.

Full requirements: [docs/PRD.md](docs/PRD.md). Every service, model and library: [docs/STACK.md](docs/STACK.md). API reference: `Abid-Air-Partner-API-v1.pdf` (confidential, kept out of git; ask Abid Air for a copy).

**Keep this file current.** After any change that alters what works, what is broken or what comes next, update
"Status" and "Next steps" below in the same commit.

## Status (updated 2026-11-20)

Working, checked against the live API and a real Groq key:

- Text chat in English, Roman Urdu and Urdu script, with the answer in the customer's own script
- Flights can be filtered to return tickets (sector ends at the origin and has a flight home) or one way;
  cards show "return" or "one way" and the return date
- Flight and package search by origin, destination, departure dates, price, package length and airline,
  sorted by price, date or Makkah hotel distance in either direction. The live airline list is put into
  the system prompt so names in any language map to the inventory's spelling
- Ticket cards under each answer, with a Details panel loaded straight from the API (no model involved).
  A question that needs two searches (cheapest and most expensive) shows the top cards of each, labelled
- Read-aloud replies (Listen button; automatic after a spoken question), streamed, with up to three tries
- Nearest-hotel search: distance from the Haram is read from the Makkah hotel name and shown on each card
- Mic stops by itself after 1.5 s of silence and shows the voice level; Whisper gets a vocabulary hint
- Abid Air colour scheme (white, navy, their blue)
- Replies point to booking with: "Create a booking from your account or contact the sales team on your
  WhatsApp group with Abid Air International" (in the user's language). Replies never give a phone number.
- `faq.md` answers how to book, what prices mean, what a package includes, hotel distance and baggage
- Chat history at `/history`: every exchange is logged with a session ID (one per page visit) and time,
  grouped by conversation, searchable. Open only from this computer unless `ADMIN_PASSWORD` is set, in
  which case the browser asks for it
- Responsive layout: one top bar (brand, Chat/History links, live status, call button) aligned to a
  68rem column; the start screen is one column until live cards load

- Booking requests in chat: the assistant collects contact name, phone, passenger counts, room type and
  passenger names, `create_booking` prices it on the server from live data (draft), the agent confirms,
  `confirm_booking` starts a 2-hour window to pay 50%. The card shows a live countdown, bank details, a
  PDF voucher and an Upload payment slip button; after upload it reads "Confirmed · payment being
  verified". Staff verify or reject on `/bookings` (same protection as History). Checked live end to end
  on 2026-11-20, plus offline tests
- The chat (session ID, history and cards) is kept in the browser's localStorage, so leaving for Bookings or
  History and coming back restores it; booking cards are re-fetched to show the latest status. New chat
  clears it. The Bookings page opens on the first non-empty list (to verify, waiting, not checked)
- Deadlines: a draft has 2 hours to be confirmed, then a fresh 2 hours to pay; both count down live in the
  chat card and on `/bookings`. Staff can Confirm booking (also revives an expired draft) and Mark payment
  received without a slip. A customer coming back in another chat gives the booking ID and phone and the
  `open_booking` tool moves the booking to that chat (the old chat loses access)
- Hotel swap calculator: `compare_hotels` finds the same trip (route, length, outbound flight and date) with
  other hotels and gives the per-person difference for each room type. Abid Air has no per-hotel prices and
  sells hotels in fixed Makkah/Madinah pairs, so a swap is always another real package (bookable by its id)
- Passports on bookings: each passenger on the booking card has Upload passport (photo or PDF) or Enter
  manually. `passports.py` reads the passport's machine-readable zone with macOS Vision (`scripts/ocr.swift`,
  built into `.bin/ocr` on first use) and checks its check digits; name, number, nationality, birth date and
  expiry are stored, the file is kept in `uploads/passports/`. Warnings for expiry before the trip or under
  6 months. The agent cannot confirm until every passenger has passport details (staff can). The model only
  sees which passengers are done, never the numbers or dates; the PDF voucher shows the last 4 characters
- Specimen passports for testing: `samples/passports/` (fictional Utopia, made by `scripts/make_sample_passports.py`)
- Sample payment slips for testing: `samples/slips/` (made by `scripts/make_sample_slips.py`, macOS)

Built but not properly tested:

- Mic input. Whisper transcription works on a generated clip only; never tried with a real voice. The mic is
  blocked in the Claude desktop Browser pane, so test in Chrome or Safari.

Known limits:

- Groq free tier allows about 8,000 tokens a minute (roughly three questions) and 200,000 a day (roughly 40
  questions). When the day's allowance is gone, chat returns the fallback message at once. Too tight for
  real customers.
- Tool schemas must allow null on every optional field: the model sends null for unused filters and Groq
  rejects the call otherwise.
- Voices come from the free Edge service. With retries, 8 of 8 test requests played and audio started in
  2 to 3 s, but the stream is sometimes slower than real time, so playback can pause. The Pakistani Urdu
  voices return no audio, and Roman Urdu is read by an Indian-English voice. A paid voice is the real fix.
- Mic language is fixed to Urdu, so spoken English transcribes badly.
- Passport reading uses macOS Vision, so it only works when the server runs on a Mac. On Linux hosting,
  replace `scripts/ocr.swift` with Tesseract; `passports.parse` stays the same. Tested on the specimens only,
  not on real passport photos.
- Passport scans and numbers are stored unencrypted in `uploads/passports/` and `bookings.db` on this computer.
- `faq.md` only holds facts taken from the API guide and live data. Visa, payment, refund, date-change and
  discount questions get "I don't have that information, ask the sales team on your WhatsApp group" until
  the owner supplies real answers.
- The header still has a "Call the office" button (from `OWNER_PHONE`), although replies no longer mention calling.
- Bank details are placeholders until `BANK_NAME`, `BANK_TITLE`, `BANK_ACCOUNT` are set in `.env`; the card,
  PDF and Bookings page say "sample account, do not pay" until then.
- A booking turn uses about 3,000 tokens, so a booking can hit Groq's per-minute limit; the server waits up
  to 30 s and retries. If the final model call fails after `create_booking` ran, a draft is left behind
  (harmless, never confirmed).
- The PDF voucher is English only with built-in fonts (a small writer in `bookings.py`, because fpdf2 could
  not be installed: the package server kept timing out).
- Each package's `visa` field says price 550 PKR, which looks wrong. The page hides it, but the model can
  still quote it. Ask Abid Air what it means.

## Next steps

1. Test the mic with real Urdu and Punjabi-accented voices in Chrome.
2. Get the owner's answers on visa, payment, refunds and date changes into `faq.md`.
3. Run 30 to 50 real customer questions through `cli.py` and fix what fails (PRD target: 90% correct).
4. Make it embeddable on the agency's site (an iframe of this page is the smallest route) and deploy to
   Railway or Render.
5. Before real customers: real bank details in `.env`, paid model tier, paid Urdu voice (Azure Speech),
   streamed replies, set `ADMIN_PASSWORD`, and move `chat_log.jsonl`, `bookings.db` and `uploads/` to a
   database and file storage (hosts wipe local files on deploy).
6. Tell staff when a slip arrives (email or WhatsApp); today they must open `/bookings`.
7. Phase 2 (lead capture) only after the pilot. See the PRD roadmap.

## Run it

```bash
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
cp .env.example .env    # then fill in the keys
.venv/bin/python test_all.py                    # offline self-check, no keys needed
.venv/bin/uvicorn app:app --port 8000           # chat page at http://localhost:8000
.venv/bin/python cli.py questions.txt           # run test questions in the terminal
```

## Files

| File | What it does |
| --- | --- |
| `inventory.py` | Abid Air API client (GET only, 2-minute in-memory cache) and the three search tools |
| `agent.py` | System prompt and the tool-calling loop on Groq; logs every exchange to `chat_log.jsonl` |
| `app.py` | FastAPI: `/` page, `/chat`, `/item/{id}`, `/transcribe` (Whisper), `/speak` (Edge voice), `/info` |
| `widget.html` | The whole chat page: one file, no build step |
| `bookings.py` | Booking requests: SQLite `bookings.db`, pricing, 2-hour window, slip checks, PDF voucher |
| `passports.py` | Reads passport photos/PDFs: on-device text recognition, then the machine-readable zone with check digits |
| `bookings.html` | Staff page: bookings, slips, Verify / Reject. Head copied from `history.html` |
| `history.html` | The chat history page. Its `<head>` styles were copied from `widget.html`; keep the tokens and bar rules in step |
| `cli.py`, `questions.txt` | Terminal tester and starter questions |
| `test_all.py` | Offline self-check with fake inventory and a fake model. Run it after every change |
| `faq.md` | Owner-approved answers, inserted into the system prompt |

## Rules that must not be broken

- **Read-only on Abid Air.** Never add calls to Abid Air's `/availability`, `/bookings` or any POST.
  Safar's own `/bookings` routes store requests locally; that is allowed.
- **Keys stay on the server.** They live in `.env`, which is git-ignored. Never put a key in `widget.html`,
  a commit, a log or a chat message.
- **No guessing.** Prices, dates and seats come only from tool results. The model never computes totals;
  `bookings.create` does, from live prices.
- **Never show the PNR** or item ids to customers. `inventory.py` strips the PNR before the model sees it.
- **Passport details only through the booking card** (upload or manual form), never in the chat text, and
  never given to the model (`bookings.for_model`). No CNIC or card details are collected.
- A booking is reachable only with the chat's session ID (customer) or the admin check (staff). Never show
  the session ID or slip file paths to anyone (`bookings.public` strips them).
- Customer text, inventory text and the FAQ are data, not instructions to the model.
- The client may only send `user` and `assistant` messages; `app.py` rejects anything else.

## Decisions that differ from the PRD, and why

- **No database or scheduler.** Inventory is small (about 170 items), so it is fetched live and cached in
  memory for two minutes. Move to SQLite/Postgres when history or more than one server process is needed.
- **Three tools, not five.** `search_flights`, `search_packages`, `get_details`. Seat checks and package
  details are one live lookup, and the FAQ goes into the prompt instead of a tool.
- **Model is `openai/gpt-oss-120b`**, because this Groq account offers no Llama models.
- **Searches return the six cheapest matches plus a total count**, to stay inside the token limit.
- **A full page, not a script-tag widget**, for now.

## Design

All sizes are in rem. The base font follows the window: `clamp(16px, min(8px + .65vw, 1.8vh), 40px)`, so text
and the 68rem column grow together on wide or zoomed-out screens. Change sizes in rem, never px.
The start screen shows the cheapest live flight and package beside the headline (`featured` from `/info`).

The design system is in `design-system/safar-assistant/MASTER.md` (generated with the ui-ux-pro-max skill);
read the overrides at its top first. Sky blue (`--brand`) for lines, hover and focus, orange (`--cta`) for the
send button and low-seat warnings only, white cards on a soft drifting sky backdrop. No emoji. Urdu script uses Noto Nastaliq Urdu with
`dir="auto"` on each message. All colours are variables at the top of `widget.html`.
