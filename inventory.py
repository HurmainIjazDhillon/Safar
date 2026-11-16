"""Read-only client for the Abid Air Partner API, and the tools the assistant can call.

Only the inventory GET endpoints are used. Booking endpoints are deliberately absent (Phase 1 is read-only).
"""
import os
import re
import time

import httpx

HERE = os.path.dirname(os.path.abspath(__file__))
if os.path.exists(os.path.join(HERE, ".env")):
    for _line in open(os.path.join(HERE, ".env")):
        if "=" in _line and not _line.startswith("#"):
            _k, _v = _line.split("=", 1)
            os.environ.setdefault(_k.strip(), _v.strip())

BASE = "https://abidairtravels.com/api/external/v1"
# shortcut: in-memory cache, not SQLite + a scheduler; upgrade when we need history or run more than one process
TTL = 120
SHOW = 6  # rows per search: keeps answers short and inside Groq's free token limit
_cache = {}


def _get(path, **params):
    return httpx.get(
        f"{BASE}/{path}",
        params=params,
        headers={"Authorization": f"Bearer {os.environ['ABID_API_KEY']}", "Accept": "application/json"},
        timeout=15,
    )


def fetch_all(path):
    hit = _cache.get(path)
    if hit and time.time() - hit[0] < TTL:
        return hit[1]
    items, page = [], 1
    while True:
        r = _get(path, page=page, limit=100)
        r.raise_for_status()
        body = r.json()
        items += body["data"]
        if page >= body["meta"]["pages"]:
            break
        page += 1
    _cache[path] = (time.time(), items)
    return items


def _depart(item):
    flights = item.get("flights") or []
    return flights[0]["depDate"][:10] if flights else ""


def _legs(item):
    return [f'{f["sectorFrom"]}-{f["sectorTo"]} {f["depDate"][:10]} {f["depTime"]} {f["flightNo"]}'
            for f in item.get("flights") or []]


def _wanted(sector, depart, origin, destination, date_from, date_to):
    stops = sector.upper().split("-")
    if origin and stops[0] != origin.upper():
        return False
    if destination and destination.upper() not in stops[1:]:
        return False
    # ISO dates compare correctly as strings; an item with no date is dropped only when a date was asked for
    if date_from and depart < date_from:
        return False
    if date_to and (not depart or depart > date_to):
        return False
    return True


def _page(rows, price):
    rows.sort(key=lambda r: (price(r), r["depart"]))
    return {"total_matches": len(rows), "showing": rows[:SHOW]}


def search_flights(origin=None, destination=None, date_from=None, date_to=None, max_price=None):
    """Group tickets, cheapest first. origin/destination are IATA codes; dates are YYYY-MM-DD departure bounds."""
    rows = [
        {"kind": "flight", "id": g["id"], "sector": g["sector"], "airline": g.get("airline"), "type": g.get("type"),
         "seats": g["availableSeats"], "depart": _depart(g), "legs": _legs(g), "fares": g["fares"]}
        for g in fetch_all("group-ticketing")
        if _wanted(g.get("sector", ""), _depart(g), origin, destination, date_from, date_to)
        and not (max_price and g["fares"]["adult"] > max_price)
    ]
    return _page(rows, lambda r: r["fares"]["adult"])


def _rooms(p):
    return {k: p["packageTotals"][k] for k in ("shared", "quad", "triple", "double") if p["packageTotals"].get(k)}


def search_packages(origin=None, date_from=None, date_to=None, max_price=None, min_days=None, max_days=None):
    """Umrah packages, cheapest first. max_price is compared with the cheapest per-person room price."""
    rows = [
        {"kind": "package", "id": p["id"], "sector": p["name"], "days": p["days"], "seats": p["availableSeats"],
         "depart": _depart(p), "prices": _rooms(p),
         "hotels": [f'{h["location"]["city"]}: {h["name"]}, {h["nights"]} nights' for h in p.get("hotels") or []]}
        for p in fetch_all("umrah-packages")
        if _rooms(p) and _wanted(p.get("name", ""), _depart(p), origin, None, date_from, date_to)
        and not (max_price and min(_rooms(p).values()) > max_price)
        and not (min_days and p["days"] < min_days)
        and not (max_days and p["days"] > max_days)
    ]
    return _page(rows, lambda r: min(r["prices"].values()))


def get_details(item_id):
    """Live (uncached) details and current seats for one flight group or package."""
    if not re.fullmatch(r"[0-9a-f]{24}", item_id or ""):
        return {"error": "invalid id"}
    for path in ("umrah-packages", "group-ticketing"):
        r = _get(f"{path}/{item_id}")
        if r.status_code == 404:
            continue
        r.raise_for_status()
        # The PNR is for partners, not for customers in a public chat.
        return {k: v for k, v in r.json()["data"].items() if k != "pnr"}
    return {"error": "not available: sold out or removed"}
