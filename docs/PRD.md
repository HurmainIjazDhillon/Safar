# Product Requirements Document: Safar Assistant

Working title. Author: Hurmain. Date: November 16, 2026. Status: Draft v0.1. Scope: Phase 1, a read-only enquiry assistant.

## 1. Summary

Safar Assistant is an AI chat and voice assistant embedded in an airline ticketing and Umrah package website. Customers ask about available flights and packages in Urdu, Roman Urdu or English, by typing or speaking, and the assistant answers from the agency's live inventory. Phase 1 is read-only: it answers enquiries and cannot create bookings. Later phases add lead capture and booking requests that the agency owner approves.

## 2. Background and problem

The agency (owned by a friend of the author) buys airline tickets in advance and sells them with Umrah packages through its own portal. The portal's inventory is exposed through an API that resellers use to show the same listings on their own websites. Bookings made on any site arrive in the owner's back office, where he approves or rejects them.

Working hypotheses, to be validated in the pilot:

- Customers ask the same availability and price questions repeatedly by phone and messaging, which costs staff time.
- Slow replies lose leads.
- Many customers type Urdu in Roman script, prefer to speak, or are not comfortable with English-only interfaces.

Pakistan-based customers are served poorly by generic English chatbots, and a voice-first Urdu assistant fits how they already ask.

## 3. Goals and non-goals

### Goals (Phase 1)

- Answer availability, price and seat questions accurately from live inventory.
- Understand and reply in Roman Urdu, Urdu script and English, by text and by voice.
- Reduce the number of routine enquiries that need a human.
- Embed on any site with a single script tag.
- Never state a price, date or seat count that did not come from the inventory data.

### Non-goals (Phase 1)

- Creating bookings, taking payments or collecting passport details.
- A WhatsApp channel, because messaging fees are a cost the project is avoiding for now.
- Guaranteed Punjabi voice support (treated as an experiment).
- Changing inventory or acting on behalf of the owner.

## 4. Users

| User | Need |
| --- | --- |
| Customer (primary) | Quick, plain-language answers on what is available and for how much, in their own language. |
| Agency owner and staff | Fewer repetitive enquiries, visibility into what customers ask, and a clear handoff when the assistant cannot help. |
| Reseller site owners (future) | The same assistant on their sites, using the same inventory API. |

## 5. User stories

- As a customer, I ask "3 lakh tak ka Umrah package dikhao" and see packages within that budget, with duration, hotel distance and seats left.
- As a customer, I tap the microphone, ask for a Lahore to Jeddah flight in Urdu, and read the answer on screen.
- As a customer, I ask something the assistant cannot answer and am shown the agency's phone number instead of a guess.
- As the owner, I review conversation logs to see what customers ask and where the assistant failed.
- As the owner, I know that every price and seat count shown comes from my own inventory data.

## 6. Functional requirements

| ID | Requirement | Priority |
| --- | --- | --- |
| FR1 | Chat widget embeddable on any page with one script tag, with right-to-left support for Urdu. | Must |
| FR2 | Accept text in Roman Urdu, Urdu script and English, and reply in the customer's style. | Must |
| FR3 | Voice input through a microphone button, with the transcript shown to the customer. | Must |
| FR4 | Search flights by route, date, airline and price. | Must |
| FR5 | Search Umrah packages by budget, duration, month and hotel distance. | Must |
| FR6 | Show seats left for each result, highlighting low availability. | Must |
| FR7 | Answer only from tool results. If data is missing, say so and show the agency's contact details. | Must |
| FR8 | Log every question, answer, tool call and failure. | Must |
| FR9 | Answer a short list of owner-approved FAQs (documents, payment methods, contact hours). | Should |
| FR10 | Optional spoken replies using text-to-speech, always shown as text as well. | Should |
| FR11 | Click-to-call and click-to-chat links to reach the owner. | Could |
| FR12 | Rate limiting and abuse protection on the chat endpoint. | Must |

## 7. Language and voice requirements

- Roman Urdu is the main typed language, followed by Urdu script and English. The model replies in the style the customer used.
- Speech-to-text must be tested on real customer voices before launch. Names, places and numbers are the known weak points.
- Punjabi is understood best-effort in text. Punjabi voice is an experiment with no commitment in Phase 1.
- Speech output needs an Urdu voice. Candidates are Edge and Azure voices; choose after listening tests.
- The transcript is always displayed so customers can see what was understood and correct it.
- Quality gate for voice: a test set of recorded questions from real customers, scored for correct intent and correct entities (city, budget, month).

## 8. System design

### Components

- **Widget:** small JavaScript chat bubble with microphone button, streamed replies and right-to-left layout.
- **Backend:** Python with FastAPI. The widget talks only to this backend, so the inventory API keys never reach the browser.
- **Inventory sync:** a scheduled job pulls listings from the agency's inventory API every few minutes and stores them locally.
- **Datastore:** SQLite while testing, Postgres in production. Stores synced inventory and conversation logs.
- **Agent:** an LLM with tool calling. Free-tier Groq with a Llama model for testing, a stronger model (Claude or GPT class) once real customers use it.
- **Speech:** Whisper on Groq for speech-to-text, Edge or Azure voices for text-to-speech.
- **Hosting:** Railway or Render for the backend.

### Agent tools

- `search_flights(origin, destination, date_range, max_price)`
- `search_packages(max_price, duration, month, hotel_distance)`
- `get_package_details(package_id)`
- `check_seats(item_id)`
- `get_faq(topic)`

### Request flow

1. The customer types or speaks a question in the widget.
2. Voice is transcribed and the transcript is shown.
3. The backend sends the question to the model with the tool list and system prompt.
4. The model calls one or more tools, which query the synced inventory.
5. The model writes the reply from the tool results only, in the customer's language and style.
6. The reply streams to the widget and the full exchange is logged.

### System prompt rules

Answer only from tool results. Reply in the customer's language and script. Never guess prices, dates or seats. If information is missing, say so and show the contact number. Do not promise bookings.

## 9. Guardrails and privacy

- No guessing: prices and seats come from tools, and the model cannot override them.
- No booking, payment or passport collection in Phase 1.
- The assistant states that it is an AI assistant and that the agency confirms all bookings.
- Customer messages and inventory text are treated as data, not instructions, to reduce prompt injection risk.
- Conversation logs are retained for a limited, agreed period and are visible only to the owner and the builder.
- Rate limits and a per-session message cap protect model and speech costs.

## 10. Success metrics

Targets are proposals to be set against a baseline measured during the pilot.

| Metric | Proposed target |
| --- | --- |
| Price and seat accuracy against the inventory API | 100% on the test set |
| Correct answers on a test set of 50 real customer questions | 90% or more |
| Enquiries resolved without staff | 50% or more of pilot enquiries |
| Response time, text | 95% under 5 seconds |
| Voice transcription correct on key entities | 85% or more on the voice test set |
| Fallback rate (assistant says it does not know) | Tracked, reviewed weekly, expected to fall each week |
| Owner satisfaction | Owner chooses to keep it running after the pilot |

## 11. Roadmap

| Phase | Scope | Exit criteria |
| --- | --- | --- |
| 1 | Read-only enquiry assistant on the website, text and voice. | Pilot metrics met with the owner and a few real customers. |
| 2 | Lead capture: name, phone and interest sent to the owner by email or dashboard. | Owner receives usable leads without manual follow-up on the chat itself. |
| 3 | Booking requests: collect passenger details and create a pending booking in the owner's back office. | Owner approves or rejects requests as he does today. |
| 4 | Extras: Punjabi voice, demand dashboard, follow-up reminders, WhatsApp when it earns money. | Decided from pilot data. |

## 12. Delivery plan for Phase 1

- **Week 1:** obtain the API documentation and a test key, build the sync job and the tools, test the agent in the terminal on 30 to 50 real questions.
- **Week 2:** build the text widget, add the microphone button and speech-to-text, add the voice test set.
- **Week 3:** add spoken replies, run the pilot with the owner and a few real customers, review logs and metrics.

A clickable prototype with sample data already exists to show the owner: https://claude.ai/artifact/K7pQN5mFuV9ZCMd1UurLrG

## 13. Risks and mitigations

| Risk | Mitigation |
| --- | --- |
| Wrong price or seat count shown to a customer | Tool-only answers, a short cache window, and a visible note that the agency confirms bookings. |
| Poor Urdu or Punjabi speech recognition | Show the transcript, test early with real voices, and ship text first if voice quality is not good enough. |
| The inventory API terms do not allow this use or limit its rate | Agree use with the owner first, cache responses, and stay within rate limits. |
| Free-tier model quality or limits | Judge it on the real question set, and budget to pay for a stronger model once real customers use it. |
| Customers expect the assistant to book | The opening message and fallback replies say what it can do, and offer the owner's contact details. |
| Cost grows with usage | Rate limits, session caps and usage logging. |

## 14. Open questions

- Does the inventory API have documentation and a test key, and what are its endpoints, rate limits and update frequency?
- Are we allowed to cache and store the listings, and for how long?
- Does the API include hotel distance, meal plans and visa-related fields, or only prices, dates and seats?
- How many enquiries does the agency receive per day, and how many are lost to slow replies? This is the pilot baseline.
- Who answers when the assistant cannot, and during which hours?
- What business model fits: a monthly fee for the owner, or a fee per reseller site that adds the widget?
- What data-privacy expectations do customers and the owner have for stored conversations?

## 15. Business model hypotheses

- Pilot with the friend's own site for a small fee, in exchange for a documented result such as hours saved and enquiries handled.
- If it works, offer the same widget to the resellers who already use his inventory API, as a monthly subscription.
- Use the results as a case study to find the next agency.

## 16. Appendix

- Prototype with sample data: https://claude.ai/artifact/K7pQN5mFuV9ZCMd1UurLrG
- Source material: product discussion between the author and Claude, November 2026.
