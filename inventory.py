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


def _airline(item):
    """Flight groups carry the airline directly; packages only on their flights."""
    return item.get("airline") or ((item.get("flights") or [{}])[0].get("airline") or "")


def airlines():
    return sorted({_airline(x) for path in ("group-ticketing", "umrah-packages") for x in fetch_all(path)} - {""})


def _same_airline(asked, actual):
    squash = lambda s: re.sub(r"[^a-z0-9]", "", s.lower())
    asked, actual = squash(asked), squash(actual)
    # an empty "asked" (e.g. a name left in Urdu script) must match nothing, not everything
    return bool(asked and actual) and (asked in actual or actual in asked)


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


def _page(rows, price, sort_by):
    """sort_by: price, date or hotel_distance, with _desc added for the reverse (price_desc = most expensive first)."""
    keys = {"price": lambda r: (price(r), r["depart"]),
            "date": lambda r: (r["depart"], price(r)),
            "hotel_distance": lambda r: (r.get("makkah_hotel_m") or 10**6, price(r))}
    # sort_by comes from the model, so anything unknown falls back to cheapest first
    rows.sort(key=keys.get(str(sort_by).removesuffix("_desc"), keys["price"]), reverse=str(sort_by).endswith("_desc"))
    # each row remembers how it was ranked, so its card can show the matching price and label
    return {"sorted_by": sort_by, "total_matches": len(rows), "showing": [{**r, "sort": sort_by} for r in rows[:SHOW]]}


def _round_trip(g):
    stops = g.get("sector", "").upper().split("-")
    # the sector ends where it starts and the ticket really has a flight home
    return len(stops) > 2 and stops[0] == stops[-1] and len(g.get("flights") or []) > 1


def _return_date(g):
    """Date of the last leg of a round trip (the flight home), or None for a one-way ticket."""
    flights = g.get("flights") or []
    return flights[-1]["depDate"][:10] if _round_trip(g) else None


def search_flights(origin=None, destination=None, date_from=None, date_to=None, max_price=None, airline=None,
                   trip=None, sort_by="price"):
    """Group tickets. origin/destination are IATA codes; dates are YYYY-MM-DD departure bounds.

    trip: "return" keeps only round trips (the ticket comes back to the origin), "one_way" only one-way tickets."""
    rows = [
        {"kind": "flight", "id": g["id"], "sector": g["sector"], "airline": g.get("airline"), "type": g.get("type"),
         "seats": g["availableSeats"], "depart": _depart(g), "returns": _return_date(g),
         "trip": "return" if _round_trip(g) else "one way", "legs": _legs(g), "fares": g["fares"]}
        for g in fetch_all("group-ticketing")
        if _wanted(g.get("sector", ""), _depart(g), origin, destination, date_from, date_to)
        and not (trip == "return" and not _round_trip(g)) and not (trip == "one_way" and _round_trip(g))
        and not (max_price and g["fares"]["adult"] > max_price)
        and not (airline and not _same_airline(airline, _airline(g)))
    ]
    return _page(rows, lambda r: r["fares"]["adult"], sort_by)


def _rooms(p):
    return {k: p["packageTotals"][k] for k in ("shared", "quad", "triple", "double") if p["packageTotals"].get(k)}


def _makkah_m(p):
    """Metres from the Haram, read from the Makkah hotel name, e.g. "Mira Shaeb or Similar (450-M)"."""
    found = [int(m.group(1)) for h in p.get("hotels") or [] if h["location"]["city"].lower().startswith("mak")
             for m in [re.search(r"\((\d+)\s*-?\s*M", h["name"], re.I)] if m]
    return min(found) if found else None


def _pkg_row(p):
    return {"kind": "package", "id": p["id"], "sector": p["name"], "days": p["days"], "seats": p["availableSeats"],
            "depart": _depart(p), "prices": _rooms(p), "makkah_hotel_m": _makkah_m(p), "airline": _airline(p),
            "hotels": [f'{h["location"]["city"]}: {h["name"]}, {h["nights"]} nights' for h in p.get("hotels") or []]}


def _trip(p):
    """Packages with the same route, length and outbound flight are the same trip with different hotels."""
    f = (p.get("flights") or [{}])[0]
    return p.get("name"), p.get("days"), f.get("flightNo"), f.get("depDate")


def _words(s):
    s = re.sub(r"\(.*?\)|\bor similar\b", " ", s.lower())
    return {w for w in re.split(r"[^a-z0-9]+", s) if len(w) > 2 and w not in ("hotel", "the", "and", "similar")}


def compare_hotels(package_id, hotel=None):
    """Swap a package's hotels: the same trip (flights, dates, length) as Abid Air offers it with other hotels.

    Abid Air has no price per hotel, only whole-package prices, so the difference of a swap is the price of
    the package with the wanted hotel minus the price of this one, room type by room type."""
    packages = fetch_all("umrah-packages")
    base = next((p for p in packages if p["id"] == package_id), None)
    if not base or not _rooms(base):
        return {"error": "package not found"}
    mine, want = _rooms(base), _words(hotel or "")
    options = []
    for p in packages:
        if _trip(p) != _trip(base) or not _rooms(p):
            continue
        row = _pkg_row(p)
        row["difference"] = {k: v - mine[k] for k, v in row["prices"].items() if k in mine}
        row["from_difference"] = min(row["prices"].values()) - min(mine.values())
        # spelled out so the answer names every hotel that changes, not only the one asked for
        row["hotel_changes"] = sorted({f'{a["location"]["city"]}: {a["name"]} -> {b["name"]}'
                                       for a, b in zip(base.get("hotels") or [], p.get("hotels") or []) if a["name"] != b["name"]})
        # a hotel matches when every meaningful word asked for appears in one of the package's hotel names
        row["has_hotel"] = bool(want) and any(want <= _words(h["name"]) for h in p.get("hotels") or [])
        row["label"] = "Your package" if p["id"] == base["id"] else ("With " + hotel.strip()) if row["has_hotel"] else None
        options.append(row)
    options.sort(key=lambda r: (r["id"] != base["id"], not r["has_hotel"], min(r["prices"].values())))
    matches = [r for r in options if r["has_hotel"] and r["id"] != base["id"]]
    return {"note": "Differences are per person, in PKR, against the customer's package, for the same flights and dates.",
            "hotel_found": bool(matches) if want else None,
            "showing": ([options[0]] + matches if matches else options)[:SHOW]}


def search_packages(origin=None, date_from=None, date_to=None, max_price=None, min_days=None, max_days=None,
                    max_hotel_distance_m=None, airline=None, sort_by="price"):
    """Umrah packages. max_price is compared with the cheapest per-person room price.

    """
    rows = [
        _pkg_row(p)
        for p in fetch_all("umrah-packages")
        if _rooms(p) and _wanted(p.get("name", ""), _depart(p), origin, None, date_from, date_to)
        and not (max_price and min(_rooms(p).values()) > max_price)
        and not (min_days and p["days"] < min_days)
        and not (max_days and p["days"] > max_days)
        and not (max_hotel_distance_m and (_makkah_m(p) or 10**6) > max_hotel_distance_m)
        and not (airline and not _same_airline(airline, _airline(p)))
    ]
    # "most expensive" ranks by each package's dearest room; everything else by its cheapest
    room = max if sort_by == "price_desc" else min
    page = _page(rows, lambda r: room(r["prices"].values()), sort_by)
    if sort_by == "price_desc":
        for r in page["showing"]:  # so the answer and the card quote the same figure
            dear = max(r["prices"], key=r["prices"].get)
            r["dearest_room"] = {"room": dear, "price": r["prices"][dear]}
    if sort_by == "hotel_distance" and rows:
        # spelled out because the model otherwise reports the price and leaves the distance out
        page["nearest_hotel_m"] = page["showing"][0]["makkah_hotel_m"]
    return page


def card_note(ids):
    """Describe cards by id from our own inventory, so nothing the browser sends reaches the model as text."""
    found = {x["id"]: x for path in ("group-ticketing", "umrah-packages") for x in fetch_all(path)}
    return "; ".join(f'{n}) id={i} {found[i].get("sector") or found[i]["name"]} departs {_depart(found[i])}'
                     for n, i in enumerate(ids, 1) if i in found)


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
