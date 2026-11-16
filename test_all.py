"""Self-check with no network: .venv/bin/python test_all.py"""
import os

os.environ.update(ABID_API_KEY="x", GROQ_API_KEY="x", OWNER_PHONE="0300-0000000")

import httpx
from fastapi.testclient import TestClient

import agent
import app
import inventory


def leg(a, b, date):
    return {"flightNo": "SV801", "depDate": date + "T00:00:00.000Z", "depTime": "16:35", "sectorFrom": a, "sectorTo": b}


GROUP = {"id": "6a9174db6190d2c2cff3f950", "sector": "MUX-JED-MUX", "airline": "SAUDI AIRLINE", "pnr": "9EPUMT",
         "type": "Umrah Groups", "availableSeats": 16, "fares": {"adult": 148000, "child": 130000, "infant": 30000},
         "flights": [leg("MUX", "JED", "2026-12-29"), leg("JED", "MUX", "2027-01-18")]}
CHEAP = {**GROUP, "id": "6a9174db6190d2c2cff3f951", "fares": {"adult": 90000}, "flights": [leg("MUX", "JED", "2026-11-20")]}
PACKAGE = {"id": "65fd12ab34cd56ef7890abcd", "name": "LHE-JED-LHE", "days": 21, "availableSeats": 12,
           "packageTotals": {"double": 285000, "triple": 255000, "quad": 235000, "shared": 220000, "infant": 45000},
           "flights": [leg("LHE", "JED", "2026-12-14")],
           "hotels": [{"name": "Mather al Jiwar (550-M)", "location": {"city": "Makkah"}, "nights": 6}]}
inventory.fetch_all = lambda path: [GROUP, CHEAP] if path == "group-ticketing" else [PACKAGE]

found = inventory.search_flights("mux", "JED")
assert found["total_matches"] == 2 and found["showing"][0]["id"] == CHEAP["id"]  # cheapest first
assert "pnr" not in found["showing"][0] and "9EPUMT" not in str(found)
assert inventory.search_flights(origin="LHE")["total_matches"] == 0
assert inventory.search_flights(destination="MUX")["total_matches"] == 2  # the return leg counts as a stop
assert inventory.search_flights(max_price=100000)["total_matches"] == 1
assert inventory.search_flights(date_from="2026-12-01", date_to="2026-12-31")["showing"][0]["id"] == GROUP["id"]
assert inventory.search_packages(max_price=220000)["showing"][0]["prices"]["shared"] == 220000
assert inventory.search_packages(max_price=200000)["total_matches"] == 0
assert inventory.search_packages(min_days=22)["total_matches"] == 0
assert inventory.search_packages(origin="MUX")["total_matches"] == 0
assert inventory.get_details("../bookings") == {"error": "invalid id"}

# Agent loop: fake Groq asks for a tool, then answers.
turns = [
    {"content": None, "tool_calls": [{"id": "1", "function": {"name": "search_flights",
                                                               "arguments": '{"origin": "MUX"}'}}]},
    {"content": "PKR 90,000"},
]
sent = []


def fake_post(url, json=None, **kw):
    sent.append(json)
    return httpx.Response(200, json={"choices": [{"message": turns[len(sent) - 1]}]}, request=httpx.Request("POST", url))


httpx.post = fake_post
agent.log = lambda **row: None
answer, calls, shown = agent.reply([{"role": "user", "content": "Multan se ticket?"}])
assert answer == "PKR 90,000" and calls == [{"tool": "search_flights", "args": {"origin": "MUX"}}]
assert [r["id"] for r in shown] == [CHEAP["id"], GROUP["id"]]
tool_msg = sent[1]["messages"][-1]
assert tool_msg["role"] == "tool" and "90000" in tool_msg["content"] and "9EPUMT" not in tool_msg["content"]

client = TestClient(app.app)
assert client.post("/chat", json={"messages": [{"role": "system", "content": "hi"}]}).status_code == 422
sent.clear()
body = client.post("/chat", json={"messages": [{"role": "user", "content": "hi"}]}).json()
assert len(body["items"]) == 2 and CHEAP["id"] in body["memo"] and body["lookups"][0]["tool"] == "search_flights"
sent.clear()
turns[0] = None  # Groq returns garbage -> the customer still gets the fallback with the phone number
body = client.post("/chat", json={"messages": [{"role": "user", "content": "hi"}]}).json()
assert "0300-0000000" in body["reply"] and body["items"] == [] and body["memo"] == ""
assert client.get("/item/not-an-id").json() == {"error": "invalid id"}
assert client.post("/transcribe", content=b"").status_code == 413
assert client.post("/speak", json={"text": ""}).status_code == 422
assert client.get("/info").json() == {"phone": "0300-0000000", "counts": {"flights": 2, "packages": 1}}
print("all checks passed")
