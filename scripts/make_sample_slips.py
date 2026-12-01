"""Draw three SAMPLE payment screenshots for testing the slip upload. Run: .venv/bin/python scripts/make_sample_slips.py

Each one is watermarked "SAMPLE - TEST ONLY - NOT A REAL PAYMENT", uses a fictional bank, and pays the sample
account, so it cannot pass as a real receipt. macOS only: the SVG is turned into a PNG with sips.
"""
import os
import subprocess
import tempfile
from html import escape

OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "samples", "slips")

SLIPS = [
    ("mobile-transfer", "Demo Bank mobile", "#0369a1", "Funds transferred", [
        ("Amount", "PKR 325,000"), ("To", "Abid Air International (sample)"), ("Account", "PK00 DEMO 0000 0000 0000 0000"),
        ("From", "Ali Khan Travels"), ("Transfer note", "SAF-7K3QX9"), ("Reference", "DM-2611-48213"),
        ("Date", "19 Nov 2026, 10:42 PM")]),
    ("ibft-receipt", "Sample Bank IBFT", "#166534", "IBFT successful", [
        ("Amount", "PKR 142,500"), ("Beneficiary", "Abid Air International (sample)"), ("IBAN", "PK00 DEMO 0000 0000 0000 0000"),
        ("Sender", "Sara Tours and Travel"), ("Purpose", "SAF-M4WPZ2 Umrah booking"), ("Transaction ID", "IBFT-90017733"),
        ("Date", "19 Nov 2026, 11:05 PM")]),
    ("raast-transfer", "Test Wallet Raast", "#7c2d12", "Raast payment sent", [
        ("Amount", "PKR 91,000"), ("To", "Abid Air International (sample)"), ("Raast ID", "0300 0000000 (sample)"),
        ("From", "Hamza Ahmed"), ("Message", "SAF-B8TQ5N"), ("Raast ref", "RST-5520-0193"),
        ("Date", "19 Nov 2026, 11:31 PM")]),
]


def svg(app, color, headline, rows):
    w, h = 720, 1280
    lines = "".join(
        f'<text x="64" y="{560 + i * 92}" font-size="26" fill="#64748b">{escape(k)}</text>'
        f'<text x="64" y="{598 + i * 92}" font-size="32" fill="#0f172a" font-weight="600">{escape(v)}</text>'
        for i, (k, v) in enumerate(rows[1:]))
    marks = "".join(
        f'<text x="{x}" y="{y}" font-size="44" font-weight="800" fill="#dc2626" fill-opacity=".22" '
        f'transform="rotate(-30 {x} {y})">SAMPLE · TEST ONLY · NOT A REAL PAYMENT</text>'
        for x, y in ((-80, 420), (-80, 760), (-80, 1100)))
    return f'''<svg xmlns="http://www.w3.org/2000/svg" width="{w}" height="{h}" font-family="Helvetica, Arial, sans-serif">
<rect width="{w}" height="{h}" fill="#f8fafc"/>
<rect width="{w}" height="150" fill="{color}"/>
<text x="64" y="92" font-size="34" fill="#fff" font-weight="700">{escape(app)}</text>
<circle cx="{w // 2}" cy="290" r="62" fill="#dcfce7"/>
<path d="M{w // 2 - 28} 292 l20 20 l38 -42" stroke="#16a34a" stroke-width="10" fill="none" stroke-linecap="round" stroke-linejoin="round"/>
<text x="{w // 2}" y="410" font-size="36" text-anchor="middle" fill="#0f172a" font-weight="700">{escape(headline)}</text>
<text x="{w // 2}" y="470" font-size="54" text-anchor="middle" fill="#0f172a" font-weight="800">{escape(rows[0][1])}</text>
<line x1="64" x2="{w - 64}" y1="510" y2="510" stroke="#cbd5e1" stroke-width="2"/>
{lines}
<rect x="40" y="{h - 110}" width="{w - 80}" height="70" rx="14" fill="#fee2e2"/>
<text x="{w // 2}" y="{h - 65}" font-size="26" text-anchor="middle" fill="#b91c1c" font-weight="700">Test image for Safar. Not a real bank receipt</text>
{marks}
</svg>'''


os.makedirs(OUT, exist_ok=True)
with tempfile.TemporaryDirectory() as tmp:
    for name, app, color, headline, rows in SLIPS:
        src = os.path.join(tmp, f"sample-{name}.svg")
        open(src, "w", encoding="utf-8").write(svg(app, color, headline, rows))
        dest = os.path.join(OUT, f"sample-{name}.png")
        subprocess.run(["sips", "-s", "format", "png", src, "--out", dest], check=True, capture_output=True)
        print("wrote", f"samples/slips/sample-{name}.png")
