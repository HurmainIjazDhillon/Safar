"""Draw two SPECIMEN passport data pages for testing the passport upload. Run: .venv/bin/python scripts/make_sample_passports.py

They use ICAO's fictional country Utopia (code UTO) and invented people, carry a large SPECIMEN mark, and have a
machine-readable zone with correct check digits, so the reader can be tested end to end. macOS only (sips).
"""
import os
import subprocess
import tempfile
from html import escape

OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "samples", "passports")


def check(s):
    vals = {**{str(i): i for i in range(10)}, "<": 0, **{chr(65 + i): 10 + i for i in range(26)}}
    return str(sum(vals[c] * (7, 3, 1)[i % 3] for i, c in enumerate(s)) % 10)


def mrz(surname, given, number, nat, dob, sex, expiry):
    l1 = f"P<UTO{surname}<<{given.replace(' ', '<')}".ljust(44, "<")[:44]
    num = number.ljust(9, "<")
    body = f"{num}{check(num)}{nat}{dob}{check(dob)}{sex}{expiry}{check(expiry)}" + "<" * 14 + check("<" * 14)
    return l1, body + check(f"{num}{check(num)}{dob}{check(dob)}{expiry}{check(expiry)}{'<' * 14}{check('<' * 14)}")


PEOPLE = [("KHAN", "ALI", "AB1234567", "UTO", "900515", "M", "320531", "Ali Khan", "15 May 1990", "31 May 2032"),
          ("KHAN", "SARA", "AB7654321", "UTO", "930822", "F", "310118", "Sara Khan", "22 Aug 1993", "18 Jan 2031")]


def svg(p):
    surname, given, number, nat, dob, sex, expiry, name, dob_t, exp_t = p
    l1, l2 = mrz(surname, given, number, nat, dob, sex, expiry)
    rows = [("Surname", surname), ("Given names", given), ("Nationality", "UTOPIAN"), ("Date of birth", dob_t),
            ("Sex", sex), ("Passport No.", number), ("Date of expiry", exp_t)]
    fields = "".join(f'<text x="330" y="{150 + i * 52}" font-size="15" fill="#64748b">{k}</text>'
                     f'<text x="330" y="{172 + i * 52}" font-size="22" fill="#0f172a" font-weight="700">{escape(v)}</text>'
                     for i, (k, v) in enumerate(rows))
    return f'''<svg xmlns="http://www.w3.org/2000/svg" width="1000" height="640" font-family="Helvetica, Arial, sans-serif">
<rect width="1000" height="640" fill="#eef4ee"/>
<text x="40" y="60" font-size="26" font-weight="700" fill="#14532d">UTOPIA · PASSPORT (SPECIMEN)</text>
<rect x="40" y="110" width="250" height="310" rx="10" fill="#cbd5e1"/>
<circle cx="165" cy="220" r="62" fill="#94a3b8"/><rect x="85" y="300" width="160" height="110" rx="60" fill="#94a3b8"/>
{fields}
<rect x="0" y="500" width="1000" height="140" fill="#ffffff"/>
<text x="40" y="560" font-size="34" font-family="Courier New, Courier, monospace" font-weight="700" fill="#0f172a">{escape(l1)}</text>
<text x="40" y="610" font-size="34" font-family="Courier New, Courier, monospace" font-weight="700" fill="#0f172a">{escape(l2)}</text>
<text x="560" y="380" font-size="64" font-weight="800" fill="#dc2626" fill-opacity=".35" transform="rotate(-18 560 380)">SPECIMEN · TEST ONLY</text>
</svg>'''


os.makedirs(OUT, exist_ok=True)
with tempfile.TemporaryDirectory() as tmp:
    for p in PEOPLE:
        base = os.path.join(OUT, "specimen-passport-" + p[1].lower())
        src = os.path.join(tmp, "p.svg")
        open(src, "w").write(svg(p))
        subprocess.run(["sips", "-s", "format", "png", src, "--out", base + ".png"], check=True, capture_output=True)
        subprocess.run(["sips", "-s", "format", "pdf", base + ".png", "--out", base + ".pdf"], check=True, capture_output=True)
        print("wrote", base + ".png and .pdf", mrz(*p[:7]))
