"""Safar booking requests: stored here, never sent to Abid Air (the API key is read-only).

Flow: draft (2 hours to check the details) -> awaiting_payment (a fresh 2 hours to pay 50%) -> payment_submitted
-> payment_verified / payment_rejected. A draft or awaiting_payment booking past its deadline reads as expired.
Staff can confirm a draft for the agent and mark a payment received without a slip. Staff create the real Abid Air booking by hand.
"""
import json
import math
import os
import re
import secrets
import sqlite3
import time
from datetime import date, datetime, timedelta, timezone

import inventory
import passports

# shortcut: SQLite file on this computer; move to Postgres before hosting (hosts wipe local files on deploy)
DB = os.path.join(inventory.HERE, "bookings.db")
UPLOADS = os.path.join(inventory.HERE, "uploads")
WINDOW = timedelta(hours=2)
PKT = timezone(timedelta(hours=5))
ROOMS = ("shared", "quad", "triple", "double")
NAME = re.compile(r"^[A-Za-z][A-Za-z .'-]{1,59}$")
PHONE = re.compile(r"^\+?[0-9 -]{7,20}$")
MAX_SLIP = 5_000_000
IMAGE = {b"\x89PNG": "png", b"\xff\xd8\xff": "jpg", b"RIFF": "webp"}
COLUMNS = ("id", "session", "created", "confirmed", "expires_at", "status", "item", "contact", "phone",
           "adults", "children", "infants", "room", "passengers", "total", "due_now", "slip", "reviewed", "documents")
JSON_COLUMNS = ("item", "passengers", "documents")
DOC_TYPES = {**IMAGE, b"%PDF": "pdf"}
MAX_DOC = 10_000_000
PASSPORT_NO = re.compile(r"^[A-Z0-9]{6,9}$")
PLACEHOLDER, PLACEHOLDER_RE = "Passenger {}", re.compile(r"^Passenger \d+$")


class BookingError(Exception):
    """A problem the customer can fix; the message is safe to show them."""


def _db():
    con = sqlite3.connect(DB)
    con.execute(f"CREATE TABLE IF NOT EXISTS bookings ({', '.join(c + (' PRIMARY KEY' if c == 'id' else '') for c in COLUMNS)})")
    have = {r[1] for r in con.execute("PRAGMA table_info(bookings)")}
    for c in COLUMNS:  # bookings made before a column existed
        if c not in have:
            con.execute(f"ALTER TABLE bookings ADD COLUMN {c}")
    return con


def _now():
    return datetime.now(PKT)


def _row(r):
    b = dict(zip(COLUMNS, r))
    b["item"], b["passengers"] = json.loads(b["item"]), json.loads(b["passengers"])
    b["documents"] = json.loads(b["documents"]) if b.get("documents") else [None] * len(b["passengers"])
    if b["status"] == "draft" and not b["expires_at"]:  # drafts made before drafts had a deadline
        b["expires_at"] = (datetime.fromisoformat(b["created"]) + WINDOW).isoformat(timespec="seconds")
    if b["status"] in ("draft", "awaiting_payment") and _now().isoformat() > b["expires_at"]:
        b["status"] = "expired"
        b["was"] = "draft" if not b["confirmed"] else "awaiting_payment"
    return b


def _load(booking_id, session=None):
    with _db() as con:
        r = con.execute(f"SELECT {', '.join(COLUMNS)} FROM bookings WHERE id = ?", (booking_id,)).fetchone()
    if not r:
        raise BookingError("No booking with that ID.")
    b = _row(r)
    # the session UUID is the customer's only key to their booking
    if session is not None and not secrets.compare_digest(b["session"] or "", session):
        raise PermissionError("This booking belongs to another chat.")
    return b


def _save(b, **changes):
    b.update(changes)
    with _db() as con:
        sets = ", ".join(f"{k} = ?" for k in changes)
        con.execute(f"UPDATE bookings SET {sets} WHERE id = ?",
                    [json.dumps(v) if k in JSON_COLUMNS else v for k, v in changes.items()] + [b["id"]])
    return b


def public(b):
    """What the customer (and staff) see: no session key, no file paths. agent.py strips passport details further."""
    docs = [{k: v for k, v in d.items() if k != "file"} | {"has_file": bool(d.get("file"))} if d else None
            for d in b.get("documents") or []]
    return {k: v for k, v in b.items() if k not in ("session", "slip", "was", "documents")} | {
        "slip_uploaded": bool(b.get("slip")), "documents": docs}


def for_model(b):
    """What the model sees: whether each passenger's passport is in, never the numbers or dates."""
    p = public(b)
    p["passports"] = [{"passenger": n, "added": bool(d), "check": d.get("warning") if d else None}
                      for n, d in zip(b["passengers"], b.get("documents") or [])]
    return {k: v for k, v in p.items() if k not in ("documents", "item")} | {"route": b["item"]["sector"]}


def create(session, item_id, contact_name, phone, adults, passenger_names=None, children=0, infants=0, room_type=None):
    if not session:
        raise BookingError("Open the chat page to make a booking.")
    adults, children, infants = int(adults or 0), int(children or 0), int(infants or 0)
    if not 1 <= adults <= 9 or not 0 <= children <= 9 or not 0 <= infants <= adults:
        raise BookingError("Use 1 to 9 adults, up to 9 children, and no more infants than adults.")
    names = [n.strip() for n in passenger_names or [] if n and n.strip()]
    count = adults + children + infants
    if not names:  # names come from the passports added on the card
        names = [PLACEHOLDER.format(n) for n in range(1, count + 1)]
    elif len(names) != count:
        raise BookingError(f"Give one name for each of the {count} passengers, or none and add passports on the card.")
    if not all(NAME.fullmatch(n) or PLACEHOLDER_RE.fullmatch(n) for n in names) or not NAME.fullmatch(contact_name.strip()):
        raise BookingError("Write every name in English letters, as on the passport.")
    if not PHONE.fullmatch(phone or ""):
        raise BookingError("Give a phone number with digits only, for example +923001234567.")

    item = inventory.get_details(item_id)  # live: price and seats as they are now
    if "error" in item:
        raise BookingError("This option is no longer available. Search again for another.")
    if adults + children > item.get("availableSeats", 0):
        raise BookingError(f"Only {item.get('availableSeats', 0)} seats are left on this option.")

    if "packageTotals" in item:
        t, room = item["packageTotals"], (room_type or "").lower()
        if room not in ROOMS or not t.get(room):
            raise BookingError("Choose a room type: shared, quad, triple or double.")
        lines = [(f"Adult, {room} room", adults, t[room]), ("Child with bed", children, t.get("childWithBed")),
                 ("Infant", infants, t.get("infant"))]
        kind, sector = "package", item["name"]
    else:
        f, room = item["fares"], None
        lines = [("Adult", adults, f["adult"]), ("Child", children, f.get("child")), ("Infant", infants, f.get("infant"))]
        kind, sector = "flight", item["sector"]
    lines = [(label, n, price) for label, n, price in lines if n]
    if any(price is None for _, _, price in lines):
        raise BookingError("This option has no price for that passenger type. Ask the sales team.")
    total = sum(n * price for _, n, price in lines)

    snapshot = {"id": item["id"], "kind": kind, "sector": sector, "airline": inventory._airline(item),
                "days": item.get("days"), "depart": inventory._depart(item), "legs": inventory._legs(item),
                "hotels": [f'{h["location"]["city"]}: {h["name"]}, {h["nights"]} nights' for h in item.get("hotels") or []],
                "lines": lines}
    b = {"id": "SAF-" + "".join(secrets.choice("ABCDEFGHJKLMNPQRSTUVWXYZ23456789") for _ in range(6)),
         "session": session, "created": _now().isoformat(timespec="seconds"), "confirmed": None,
         "expires_at": (_now() + WINDOW).isoformat(timespec="seconds"),
         "status": "draft", "item": snapshot, "contact": contact_name.strip(), "phone": phone.strip(),
         "adults": adults, "children": children, "infants": infants, "room": room, "passengers": names,
         "total": total, "due_now": math.ceil(total / 2), "slip": None, "reviewed": None,
         "documents": [None] * len(names)}
    with _db() as con:
        con.execute(f"INSERT INTO bookings VALUES ({', '.join('?' * len(COLUMNS))})",
                    [json.dumps(b[c]) if c in JSON_COLUMNS else b[c] for c in COLUMNS])
    return b


def confirm(session, booking_id, staff=False):
    """The agent confirms their own draft. Staff (session None, staff=True) may also revive an expired draft."""
    b = _load(booking_id, None if staff else session)
    if b["status"] == "expired" and b.get("was") == "draft" and not staff:
        raise BookingError("This draft is more than 2 hours old. Ask to book again, or ask the sales team.")
    if b["status"] not in ("draft", "expired") or (b["status"] == "expired" and b.get("was") != "draft"):
        return b  # confirming twice is harmless
    missing = [n for n, d in zip(b["passengers"], b["documents"]) if not d]
    if missing and not staff:
        raise BookingError("Add the passport details for " + ", ".join(missing) + " on the booking card first: "
                           "upload a photo or PDF of the passport, or enter them manually.")
    now = _now()
    return _save(b, status="awaiting_payment", confirmed=now.isoformat(timespec="seconds"),
                 expires_at=(now + WINDOW).isoformat(timespec="seconds"))


def get(booking_id, session=None):
    return _load(booking_id, session)


def list_all():
    with _db() as con:
        rows = con.execute(f"SELECT {', '.join(COLUMNS)} FROM bookings ORDER BY created DESC").fetchall()
    return [_row(r) for r in rows]


def attach_slip(session, booking_id, data):
    b = _load(booking_id, session)
    if b["status"] == "expired":
        raise BookingError("The 2-hour payment window has closed. Ask the assistant to book again.")
    if b["status"] not in ("awaiting_payment", "payment_rejected"):
        raise BookingError("This booking is not waiting for a payment slip.")
    if not 0 < len(data) <= MAX_SLIP:
        raise BookingError("Upload an image under 5 MB.")
    ext = next((e for magic, e in IMAGE.items() if data.startswith(magic)), None)
    if not ext or (ext == "webp" and data[8:12] != b"WEBP"):
        raise BookingError("Upload a PNG, JPG or WebP screenshot.")
    os.makedirs(UPLOADS, exist_ok=True)
    name = f"{b['id']}-{int(time.time())}.{ext}"
    with open(os.path.join(UPLOADS, name), "wb") as f:
        f.write(data)
    return _save(b, status="payment_submitted", slip=name)


def claim(session, booking_id, phone):
    """Reopen a booking in a new chat: the booking ID plus the phone number it was made with."""
    digits = lambda s: re.sub(r"\D", "", s or "")[-10:]
    try:
        b = _load((booking_id or "").strip().upper())
    except BookingError:
        b = None
    if not b or len(digits(phone)) < 10 or digits(phone) != digits(b["phone"]):
        raise BookingError("That booking ID and phone number do not match.")
    return _save(b, session=session) if session else b


def _editable(session, booking_id, index):
    b = _load(booking_id, session)
    if b["status"] not in ("draft", "awaiting_payment", "payment_rejected"):
        raise BookingError("Passport details can only be changed before the payment slip is sent. Ask the sales team.")
    if not 0 <= index < len(b["passengers"]):
        raise BookingError("No such passenger on this booking.")
    return b


def _warning(doc, booking):
    """Something the agent should look at before confirming, or None."""
    depart = booking["item"].get("depart") or date.today().isoformat()
    if doc["expiry"] <= depart:
        return "passport expires before the trip"
    # Saudi Arabia asks for at least 6 months of passport validity on arrival
    if doc["expiry"] < (date.fromisoformat(depart) + timedelta(days=182)).isoformat():
        return "passport has less than 6 months left at departure"
    return doc.get("warning")


def add_passport(session, booking_id, index, data):
    """Read a passport photo or PDF for passenger `index` (from 0). The file is kept with the booking."""
    b = _editable(session, booking_id, index)
    if not 0 < len(data) <= MAX_DOC:
        raise BookingError("Upload a file under 10 MB.")
    ext = next((e for magic, e in DOC_TYPES.items() if data.startswith(magic)), None)
    if not ext or (ext == "webp" and data[8:12] != b"WEBP"):
        raise BookingError("Upload a photo (JPG, PNG, WebP) or a PDF of the passport.")
    folder = os.path.join(UPLOADS, "passports")
    os.makedirs(folder, exist_ok=True)
    name = f"{b['id']}-p{index + 1}-{int(time.time())}.{ext}"
    path = os.path.join(folder, name)
    with open(path, "wb") as f:
        f.write(data)
    try:
        read = passports.read(path)
    except passports.PassportError as e:
        os.remove(path)
        raise BookingError(str(e))
    doc = {k: read[k] for k in ("name", "passport", "nationality", "dob", "sex", "expiry")} | {
        "source": "upload", "file": f"passports/{name}",
        "warning": ("please check the " + ", ".join(read["problems"])) if read["problems"] else None}
    doc["warning"] = _warning(doc, b)
    old = b["documents"][index]
    docs, names = list(b["documents"]), list(b["passengers"])
    docs[index] = doc
    if read["name"] and NAME.fullmatch(read["name"]):
        names[index] = read["name"]  # the passport spelling is the one the airline needs
    b = _save(b, documents=docs, passengers=names)
    if old and old.get("file"):
        _remove(old["file"])
    return b


def set_passport(session, booking_id, index, passport, nationality, dob, expiry, name=None):
    """Passport details typed by the agent instead of uploading."""
    b = _editable(session, booking_id, index)
    passport, nationality = (passport or "").replace(" ", "").upper(), (nationality or "").strip().upper()
    if not PASSPORT_NO.fullmatch(passport):
        raise BookingError("A passport number is 6 to 9 letters and digits, for example AB1234567.")
    if not re.fullmatch(r"[A-Z ]{3,30}", nationality):
        raise BookingError("Write the nationality in English, for example PAK or Pakistan.")
    try:
        dob_d, exp_d = date.fromisoformat(dob), date.fromisoformat(expiry)
    except (TypeError, ValueError):
        raise BookingError("Give the dates as day, month and year.")
    if not date(1900, 1, 1) < dob_d < date.today() or exp_d <= date.today():
        raise BookingError("Check the dates: the birth date must be in the past and the passport must not be expired.")
    if name and not NAME.fullmatch(name.strip()):
        raise BookingError("Write the name in English letters, as on the passport.")
    if not (name or "").strip() and PLACEHOLDER_RE.fullmatch(b["passengers"][index]):
        raise BookingError("Write the passenger's name as on the passport.")
    old = b["documents"][index]
    doc = {"name": (name or b["passengers"][index]).strip(), "passport": passport, "nationality": nationality,
           "dob": dob_d.isoformat(), "sex": None, "expiry": exp_d.isoformat(), "source": "manual",
           "file": old.get("file") if old else None, "warning": None}
    doc["warning"] = _warning(doc, b)
    docs, names = list(b["documents"]), list(b["passengers"])
    docs[index], names[index] = doc, doc["name"]
    return _save(b, documents=docs, passengers=names)


def passport_path(booking_id, index):
    b = _load(booking_id)
    d = (b["documents"] or [])[index] if 0 <= index < len(b["documents"] or []) else None
    return os.path.join(UPLOADS, d["file"]) if d and d.get("file") else None


def _remove(rel):
    try:
        os.remove(os.path.join(UPLOADS, rel))
    except FileNotFoundError:
        pass


def delete(booking_id):
    """Staff only. Removes the booking, its slip and its passport files; there is no undo."""
    b = _load(booking_id)
    for rel in [b["slip"]] + [d.get("file") for d in b["documents"] if d]:
        if rel:
            _remove(rel)
    with _db() as con:
        con.execute("DELETE FROM bookings WHERE id = ?", (b["id"],))


def slip_path(booking_id):
    b = _load(booking_id)
    return os.path.join(UPLOADS, b["slip"]) if b["slip"] else None


def review(booking_id, ok):
    b = _load(booking_id)
    # staff may also mark money seen in the bank as received before any slip arrives
    if b["status"] != "payment_submitted" and not (ok and b["status"] in ("awaiting_payment", "expired") and b["confirmed"]):
        raise BookingError("Only a booking with an uploaded slip can be reviewed.")
    return _save(b, status="payment_verified" if ok else "payment_rejected", reviewed=_now().isoformat(timespec="seconds"))


def bank():
    keys = {"name": "BANK_NAME", "title": "BANK_TITLE", "account": "BANK_ACCOUNT"}
    d = {k: os.environ.get(v, "").strip() for k, v in keys.items()}
    d["sample"] = not all(d.values()) or any("REPLACE" in v.upper() for v in d.values())
    if d["sample"]:
        d.update(name="Demo Bank (sample)", title="Abid Air International (sample)", account="PK00 DEMO 0000 0000 0000 0000")
    return d


def _when(iso):
    return datetime.fromisoformat(iso).strftime("%d %b %Y, %I:%M %p") + " PKT" if iso else "-"


class _Pdf:
    """Text-only PDF with the built-in Helvetica fonts, written with the standard library.

    shortcut: no images, no Urdu, simple word wrap; switch to a PDF library (fpdf2) if the voucher needs a logo
    or Urdu text. fpdf2 could not be installed here because the package server kept timing out."""

    W, H, M = 595, 842, 50  # A4 in points, margin

    def __init__(self):
        self.pages, self.ops, self.y = [], [], self.H - self.M

    def _page(self):
        self.pages.append(self.ops)
        self.ops, self.y = [], self.H - self.M

    def text(self, s, size=10, bold=False, x=None, color=(0, 0, 0), wrap=95, gap=4):
        x = self.M if x is None else x
        words, lines, line = str(s).split(), [], ""
        for w in words:  # wrap by character count; Helvetica averages about half the font size per character
            if line and len(line) + len(w) + 1 > wrap:
                lines.append(line)
                line = w
            else:
                line = f"{line} {w}".strip()
        for ln in lines + [line]:
            if self.y < self.M + size:
                self._page()
            safe = ln.encode("latin-1", "replace").decode("latin-1").replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
            r, g, b = (c / 255 for c in color)
            self.ops.append(f"BT /F{2 if bold else 1} {size} Tf {r:.2f} {g:.2f} {b:.2f} rg {x} {self.y - size} Td ({safe}) Tj ET")
            self.y -= size + gap
        return self

    def row(self, label, value):
        top = self.y
        self.text(label, color=(110, 110, 110))
        self.y = top
        self.text(value, x=self.M + 150, wrap=65)

    def space(self, pts=8):
        self.y -= pts

    def output(self):
        self._page()
        objs = ["<< /Type /Catalog /Pages 2 0 R >>", None,
                "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>",
                "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica-Bold /Encoding /WinAnsiEncoding >>"]
        kids = []
        for ops in self.pages:
            stream = "\n".join(ops).encode("latin-1")
            objs.append(f"<< /Length {len(stream)} >>\nstream\n".encode() + stream + b"\nendstream")
            objs.append(f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 {self.W} {self.H}] "
                        f"/Resources << /Font << /F1 3 0 R /F2 4 0 R >> >> /Contents {len(objs)} 0 R >>")
            kids.append(f"{len(objs)} 0 R")
        objs[1] = f"<< /Type /Pages /Kids [{' '.join(kids)}] /Count {len(kids)} >>"
        out, offsets = bytearray(b"%PDF-1.4\n"), []
        for n, o in enumerate(objs, 1):
            offsets.append(len(out))
            out += f"{n} 0 obj\n".encode() + (o if isinstance(o, bytes) else o.encode("latin-1")) + b"\nendobj\n"
        xref = len(out)
        out += f"xref\n0 {len(objs) + 1}\n0000000000 65535 f \n".encode()
        out += "".join(f"{o:010d} 00000 n \n" for o in offsets).encode()
        out += f"trailer\n<< /Size {len(objs) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode()
        return bytes(out)


def pdf(b):
    acct, it, doc = bank(), b["item"], _Pdf()
    doc.text("Abid Air International", 20, bold=True)
    doc.text("Booking request voucher", 13, color=(60, 60, 60))
    doc.text("Issued by Safar Assistant. Seats are not held until the payment is verified. "
             "The Abid Air sales team confirms the final price.", 9, color=(110, 110, 110), wrap=110)

    def section(title):
        doc.space(10)
        doc.text(title, 12, bold=True)

    section("Booking")
    doc.row("Booking ID", b["id"])
    doc.row("Status", b["status"].replace("_", " ").capitalize())
    doc.row("Requested", _when(b["created"]))
    doc.row("Pay 50% before", _when(b["expires_at"]))
    section("Trip")
    doc.row("Type", (f"Umrah package, {it['days']} days" if it.get("days") else "Umrah package")
            if it["kind"] == "package" else "Group flight")
    doc.row("Route", it["sector"])
    doc.row("Airline", (it.get("airline") or "-").title())
    doc.row("Departs", datetime.fromisoformat(it["depart"]).strftime("%d %b %Y") if it.get("depart") else "-")
    for leg in it.get("legs") or []:
        doc.row("Flight", leg)
    for h in it.get("hotels") or []:
        doc.row("Hotel", h)
    if b["room"]:
        doc.row("Room", b["room"].capitalize())
    section("Passengers")
    doc.row("Contact", f"{b['contact']}, {b['phone']}")
    for n, (name, d) in enumerate(zip(b["passengers"], b["documents"]), 1):
        doc.row(f"Passenger {n}", name)
        if d:
            # only the last 4 characters: the voucher is sent around, staff see the full number on /bookings
            doc.row("  Passport", f"****{d['passport'][-4:]}  {d['nationality']}  expires {d['expiry']}")
    section("Price (PKR)")
    for label, n, price in it["lines"]:
        doc.row(f"{label} x {n}", f"{n * price:,}  ({price:,} each)")
    doc.row("Estimated total", f"{b['total']:,}")
    doc.row("Pay now (50%)", f"{b['due_now']:,}")
    section("Pay to")
    if acct["sample"]:
        doc.text("SAMPLE ACCOUNT - DO NOT PAY. Real bank details have not been set yet.", bold=True, color=(180, 40, 30))
    doc.row("Bank", acct["name"])
    doc.row("Account title", acct["title"])
    doc.row("Account / IBAN", acct["account"])
    doc.row("Transfer note", b["id"])
    doc.space(10)
    doc.text("After paying, upload the payment screenshot in the chat with this booking ID. "
             "If 50% is not paid within 2 hours of confirming, this request expires.", 9, color=(110, 110, 110), wrap=110)
    return doc.output()
