"""Read passport details from a photo or PDF of the passport's photo page.

Text is recognised on this computer with Apple's Vision framework (scripts/ocr.swift, built on first use), then the
passport's machine-readable zone (the two lines of letters, digits and < at the bottom) is decoded. Its check
digits tell us whether the number and dates were read correctly.

shortcut: macOS only (Vision). On a Linux server swap scripts/ocr.swift for Tesseract; parse() stays the same.
"""
import os
import re
import subprocess
from datetime import date

HERE = os.path.dirname(os.path.abspath(__file__))
SRC, BIN = os.path.join(HERE, "scripts", "ocr.swift"), os.path.join(HERE, ".bin", "ocr")
VALUES = {**{str(i): i for i in range(10)}, "<": 0, **{chr(65 + i): 10 + i for i in range(26)}}
# letters the recogniser confuses with digits, tried only when a check digit fails
TO_DIGIT = str.maketrans("OQDIZSBG", "00012586")


class PassportError(Exception):
    """The file could not be read as a passport; the message is safe to show the customer."""


def _check(s):
    return str(sum(VALUES.get(c, 0) * (7, 3, 1)[i % 3] for i, c in enumerate(s)) % 10)


def _ok(field, digit):
    """The field as read, or with letter/digit confusions fixed, if that makes its check digit match."""
    one_fix = [field[:k] + c.translate(TO_DIGIT) + field[k + 1:] for k, c in enumerate(field) if c.translate(TO_DIGIT) != c]
    for candidate in [field, *one_fix, field.translate(TO_DIGIT)]:  # passport numbers mix letters and digits
        if _check(candidate) == digit.translate(TO_DIGIT):
            return candidate
    return None


def _date(yymmdd, future):
    yy, mm, dd = int(yymmdd[:2]), int(yymmdd[2:4]), int(yymmdd[4:])
    this = date.today().year % 100
    century = 2000 if future or yy <= this else 1900
    return date(century + yy, mm, dd).isoformat()


def recognise(path):
    """Text lines in the file. Builds the reader the first time."""
    if not os.path.exists(BIN) or os.path.getmtime(BIN) < os.path.getmtime(SRC):
        os.makedirs(os.path.dirname(BIN), exist_ok=True)
        subprocess.run(["swiftc", "-O", SRC, "-o", BIN], check=True, capture_output=True, timeout=300)
    r = subprocess.run([BIN, path], capture_output=True, text=True, timeout=60)
    if r.returncode != 0:
        raise PassportError("This file could not be opened. Upload a clear photo (JPG or PNG) or a PDF.")
    return r.stdout.splitlines()


def parse(lines):
    """Passport details from recognised text. Raises PassportError if no passport code is found."""
    text = [re.sub(r"\s", "", l).upper().replace("«", "<").replace("‹", "<") for l in lines]
    # line 2 of the code: number, check, nationality, birth date, check, sex, expiry, check
    pat = re.compile(r"([A-Z0-9<]{9})([0-9A-Z])([A-Z<]{3})([0-9OQDIZSBG]{6})([0-9A-Z])([MF<X])([0-9OQDIZSBG]{6})([0-9A-Z])")
    found = next(((i, m) for i, l in enumerate(text) for m in [pat.search(l)] if m), None)
    if not found:
        raise PassportError("The passport code at the bottom of the photo page could not be read. Upload a sharper, "
                            "straight photo of the whole page, or enter the details manually.")
    i, m = found
    number, n_chk, nat, dob, d_chk, sex, exp, e_chk = m.groups()
    problems = []
    number_ok, dob_ok, exp_ok = _ok(number, n_chk), _ok(dob, d_chk), _ok(exp, e_chk)
    if not number_ok:
        problems.append("passport number")
    if not dob_ok:
        problems.append("date of birth")
    if not exp_ok:
        problems.append("expiry date")
    dob, exp = (dob_ok or dob.translate(TO_DIGIT)), (exp_ok or exp.translate(TO_DIGIT))

    # line 1, just above: P, type, issuing country, SURNAME<<GIVEN<NAMES
    surname = given = ""
    for l in reversed(text[:i]):
        m1 = re.match(r"P[A-Z<]([A-Z<]{3})([A-Z<]+)$", l)
        if m1:
            names = m1.group(2).rstrip("<")  # the filler at the end is often cut short anyway
            if "<<" not in names:  # the recogniser often reads one < of the << as K
                names = re.sub(r"K<|<K", "<<", names, count=1)
            surname, _, given = names.partition("<<")
            surname, given = surname.replace("<", " ").strip(), given.replace("<", " ").strip()
            break
    # the printed "Surname" and "Given names" fields above the code settle a doubtful split
    label = lambda *keys: next((lines[j + 1].strip() for j, l in enumerate(lines[:-1])
                                 if l.strip().lower().rstrip(":") in keys), "")
    printed_s, printed_g = label("surname", "surnames"), label("given names", "given name", "given names:")
    if printed_s and printed_s.upper() != surname.upper() and printed_s.upper() in surname.upper():
        surname, given = printed_s.upper(), printed_g.upper() or given
    if not surname:
        problems.append("name")

    try:
        dob_iso, exp_iso = _date(dob, future=False), _date(exp, future=True)
    except ValueError:
        raise PassportError("The dates in the passport code could not be read. Enter the details manually.")
    return {"surname": surname.title(), "given_names": given.title(),
            "name": f"{given} {surname}".strip().title(), "passport": (number_ok or number).replace("<", ""),
            "nationality": nat.replace("<", ""), "dob": dob_iso, "sex": sex.replace("<", "X"), "expiry": exp_iso,
            "problems": problems}


def read(path):
    return parse(recognise(path))
