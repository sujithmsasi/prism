"""Seeded generator for a synthetic customer master (MDM) export in JSON, small enough to read or as big as you like.

The shape follows what such tools export: every attribute is a list of values with one winner (`ov`), some values are
objects with their own attributes (an address), and `crosswalks` lists the source records behind the customer. Every
name, address and number is invented.

Day 1 is a full export. Day 2 changes one customer in twenty-five (a new surname, a removed address, a new phone), marks
one as deleted, adds two new customers and has one new attribute, LoyaltyTier.

A big file repeats a few hundred made-up customers under new ids, so gigabytes are written in seconds.

The wide shape has about 1000 attributes in about 50 tables: the customer, addresses with a geo location, phones,
emails, preferences, marketing, products with their prices and many more lists, all in one record. A customer has a value
for about a third of the attributes, as in real exports.
"""

from __future__ import annotations

import gzip
import json
import random
import zipfile
from collections.abc import Iterator
from pathlib import Path
from typing import Any

FIRST = ["Asha", "Ravi", "Maya", "Omar", "Lena", "Tomas", "Priya", "Noah", "Ines", "Kofi", "Sara", "Jonas"]
LAST = ["Fernandes", "Okafor", "Lindqvist", "Rao", "Moreau", "Keller", "Nakata", "Silva", "Ahmed", "Novak"]
CITIES = [("Pune", "411001", "IN"), ("Lisbon", "1100-148", "PT"), ("Leeds", "LS1 4DY", "GB"), ("Porto", "4000-322", "PT"),
          ("Utrecht", "3511 AB", "NL"), ("Kochi", "682001", "IN")]
SOURCES = ["CRM", "Billing", "WebShop", "CallCentre"]
ID = "@@ID@@"  # stands for the customer id in a template
TEMPLATES = 400
FILES = {"day1": "customers_20261220.jsonl", "day2": "customers_20261221.jsonl"}
# The wide shape: how many extra attributes each part of the record has. Every name is an area and a detail.
WIDE = {"Customer": 240, "Preferences": 60, "Marketing": 60, "Products": 45, "Address": 40, "Phone": 15, "Email": 15}
# More lists of the wide shape, each with its own few attributes: one table for each.
LISTS = ["Consents", "Accounts", "Contracts", "Orders", "Visits", "Cases", "Surveys", "Households", "Relationships",
         "Identifiers", "Employments", "Educations", "Incomes", "Assets", "Vehicles", "Devices", "WebSessions",
         "AppProfiles", "SocialProfiles", "LoyaltyCards", "Vouchers", "Subscriptions", "Deliveries", "PaymentMethods",
         "BillingProfiles", "CreditChecks", "RiskFlags", "Complaints", "Claims", "Appointments", "Events",
         "Interests", "Documents", "Partners", "Territories", "Alerts", "Campaigns"]
LIST_ATTRIBUTES = 12
INSIDE = {"Products": "Prices", "Accounts": "Holders", "Contracts": "Clauses", "Orders": "Shipments"}  # lists in lists
AREAS = ["Account", "Service", "Billing", "Credit", "Contact", "Loyalty", "Household", "Channel", "Digital", "Support",
         "Consent", "Payment", "Delivery", "Contract", "Visit", "Survey", "Language", "Partner", "Risk", "Offer"]
DETAILS = ["Status", "Category", "Score", "StartDate", "EndDate", "Region", "Amount", "Count", "Flag", "Reason",
           "Source", "Level", "Group", "Method", "Period", "LastDate", "Limit", "Rating", "Owner", "Notes",
           "Rank", "Plan", "Stage", "Branch", "Budget", "Goal", "Phase", "Tier", "Zone", "Label"]
FILLED = 0.35  # share of the wide attributes that a customer has a value for
CREATED = 1_700_000_000_000  # milliseconds since 1970
DAY = 86_400_000


class _Maker:
    def __init__(self, seed: int):
        self.rng = random.Random(seed)
        self.n = 0

    def ref(self) -> str:
        self.n += 1
        return f"{self.rng.getrandbits(28):07x}{self.n:03d}"

    def value(self, name: str, value: Any, winner: bool) -> dict[str, Any]:
        return {"type": f"attributes/{name}", "ov": winner, "value": value,
                "uri": f"entities/{ID}/attributes/{name}/{self.ref()}"}

    def values(self, name: str, *values: Any) -> list[dict[str, Any]]:
        """Every value a source sent; the first is the winner, and the list is shuffled so its place says nothing."""
        items = [self.value(name, v, i == 0) for i, v in enumerate(values)]
        self.rng.shuffle(items)
        return items

    def customer(self, extra: int) -> dict[str, Any]:
        r = self.rng
        first, last = r.choice(FIRST), r.choice(LAST)
        attributes: dict[str, Any] = {
            "FirstName": self.values("FirstName", first, *([first.upper()] if r.random() < 0.4 else [])),
            "LastName": self.values("LastName", last, *([last[:4]] if r.random() < 0.3 else [])),
            "BirthDate": self.values("BirthDate", f"{r.randint(1950, 2004)}-{r.randint(1, 12):02d}-{r.randint(1, 28):02d}"),
            "Segment": self.values("Segment", r.choice(["Retail", "Premium", "Business"])),
            "Email": self.values("Email", f"{first}.{last}".lower() + f".{ID}@example.com"),
            "Phone": self.values("Phone", *(self._phone() for _ in range(r.randint(1, 2)))),
            "Address": self.values("Address", *(self._address() for _ in range(r.randint(1, 3)))),
        }
        for i in range(extra):
            name = f"Attribute{i + 1:03d}"
            attributes[name] = self.values(name, *(f"{r.choice(LAST)} \"{r.randint(1, 9999)}\" {{x}} é"
                                                   for _ in range(r.randint(1, 2))))
        return {
            "uri": f"entities/{ID}", "type": "entityTypes/Individual", "status": "active",
            "createdTime": CREATED, "updatedTime": CREATED + DAY, "attributes": attributes,
            "crosswalks": [{"uri": f"entities/{ID}/crosswalks/{self.ref()}", "type": f"sources/{s}",
                            "value": f"{s[:2].upper()}-{ID}", "updateDate": "2026-12-01T08:00:00.000Z"}
                           for s in r.sample(SOURCES, r.randint(1, 3))],
        }

    def wide_customer(self) -> dict[str, Any]:
        """A customer with every part of the wide shape in the one record."""
        r = self.rng
        record = self.customer(0)
        attributes = record["attributes"]
        attributes.update(self._details("Customer"))
        for phone in attributes["Phone"]:
            phone["value"].update(self._details("Phone"))
        for address in attributes["Address"]:
            geo = {"Latitude": self.values("GeoLocation/Latitude", f"{r.uniform(-60, 60):.6f}"),
                   "Longitude": self.values("GeoLocation/Longitude", f"{r.uniform(-170, 170):.6f}"),
                   "Accuracy": self.values("GeoLocation/Accuracy", r.choice(["Rooftop", "Street", "City"]))}
            address["value"].update({**self._details("Address"), "GeoLocation": self.values("GeoLocation", geo)})
        attributes["Email"] = self.values("Email", *(
            {"Email": self.values("Email/Email", f"{name}.{ID}@example.com"), **self._details("Email")}
            for name in ("home", "work")[:r.randint(1, 2)]))
        attributes["Preferences"] = self.values("Preferences", self._details("Preferences"))
        attributes["Marketing"] = self.values("Marketing", self._details("Marketing"))
        for name in ("Products", *LISTS):
            most = 6 if name == "Products" else 3
            if name == "Products" or r.random() < 0.5:
                attributes[name] = self.values(name, *(self._item(name, r.randint(1, 2)) for _ in range(r.randint(1, most))))
        return record

    def _item(self, name: str, inside: int) -> dict[str, Any]:
        """One item of a list, such as a product, with a code, some attributes and perhaps a list of its own."""
        r = self.rng
        item = {"Code": self.values(f"{name}/Code", f"{name[:2].upper()}{r.randint(1000, 9999)}"), **self._details(name)}
        if name in INSIDE:
            path = f"{name}/{INSIDE[name]}"
            item[INSIDE[name]] = [self.value(path, {
                "Name": self.values(f"{path}/Name", r.choice(LAST)), "Amount": self.values(f"{path}/Amount", f"{r.uniform(1, 999):.2f}"),
                "StartDate": self.values(f"{path}/StartDate", f"{r.randint(2015, 2026)}-01-01")}, True) for _ in range(inside)]
        return item

    def _details(self, part: str) -> dict[str, Any]:
        """The extra attributes of one part of the record, with a value for about a third of them."""
        r, out = self.rng, {}
        for i in range(WIDE.get(part, LIST_ATTRIBUTES)):
            if r.random() >= FILLED:
                continue
            area, detail = AREAS[i % len(AREAS)], DETAILS[i // len(AREAS)]
            name = f"{area}{detail}"
            value = (f"{r.randint(2015, 2026)}-{r.randint(1, 12):02d}-{r.randint(1, 28):02d}" if detail.endswith("Date")
                     else str(r.randint(0, 9999)) if detail in ("Score", "Count", "Rank", "Rating")
                     else f"{r.uniform(1, 9999):.2f}" if detail in ("Amount", "Limit", "Budget", "Goal")
                     else r.choice(["Y", "N"]) if detail == "Flag" else f"{detail} {r.randint(1, 40)}")
            out[name] = self.values(name if part == "Customer" else f"{part}/{name}", value)
        return out

    def _phone(self) -> dict[str, Any]:
        r = self.rng
        return {"Number": self.values("Phone/Number", f"+000 {r.randint(100, 999)} {r.randint(1000, 9999)}"),
                "Type": self.values("Phone/Type", r.choice(["Mobile", "Home", "Work"]))}

    def _address(self) -> dict[str, Any]:
        r = self.rng
        city, code, country = r.choice(CITIES)
        return {"AddressLine1": self.values("Address/AddressLine1", f"{r.randint(1, 200)} Sample Street"),
                "City": self.values("Address/City", city, *([city.upper()] if r.random() < 0.3 else [])),
                "PostalCode": self.values("Address/PostalCode", code),
                "Country": self.values("Address/Country", country)}


def _company(maker: _Maker) -> dict[str, Any]:
    """A record of another kind in the same export, which the customer object leaves out."""
    return {"uri": f"entities/{ID}", "type": "entityTypes/Organisation", "status": "active", "createdTime": CREATED,
            "updatedTime": CREATED + DAY, "attributes": {"Name": maker.values("Name", f"{maker.rng.choice(LAST)} Ltd")},
            "crosswalks": []}


def _new_customer(maker: _Maker, extra: int, wide: bool) -> dict[str, Any]:
    return maker.wide_customer() if wide else maker.customer(extra)


def _changed(record: dict[str, Any], maker: _Maker, n: int) -> dict[str, Any]:
    out = json.loads(json.dumps(record))
    out["updatedTime"] = CREATED + 2 * DAY
    attributes = out["attributes"]
    if n % 3 == 0:
        attributes["LastName"] = maker.values("LastName", "Newname")
    elif n % 3 == 1:
        attributes["Address"] = [a for a in attributes["Address"] if a["ov"]][:1]
        attributes["Segment"] = maker.values("Segment", "Private")
    else:
        attributes["Phone"].append(maker.value("Phone", maker._phone(), False))
    attributes["LoyaltyTier"] = maker.values("LoyaltyTier", "Gold")
    return out


def records(count: int, day: int = 1, extra: int = 8, seed: int = 7, wide: bool = False) -> Iterator[str]:
    """JSON text of each record, one line each. Customer ids are c0000001 and up; one record in fifty is a company."""
    base = min(count, TEMPLATES)
    made = []
    for n in range(base):
        maker = _Maker(seed * 100_000 + n)
        made.append((maker, _company(maker) if n % 50 == 49 else _new_customer(maker, extra, wide)))
    text = [json.dumps(r, ensure_ascii=False) for _, r in made]
    later = [json.dumps(_changed(r, m, n), ensure_ascii=False) if "Address" in r["attributes"] else t
             for n, ((m, r), t) in enumerate(zip(made, text))] if day > 1 else text
    for i in range(count):
        body = text[i % base]
        if day > 1 and i == 1:
            body = body.replace('"status": "active"', '"status": "deleted"', 1)
        elif day > 1 and i % 25 == 3:
            body = later[i % base]
        yield body.replace(ID, f"c{i + 1:08d}")
    if day > 1:
        for n in range(2):
            fresh = json.dumps(_new_customer(_Maker(seed * 900_000 + n), extra, wide), ensure_ascii=False)
            yield fresh.replace(ID, f"c{count + n + 1:08d}")


def write_mdm(path: str | Path, count: int = 300, *, day: int = 1, extra: int = 8, layout: str = "lines",
              seed: int = 7, max_bytes: int | None = None, wide: bool = False) -> Path:
    """Write one export. layout: lines (one record per line), array (one list) or wrapped ({"entities": [...]}). A
    name ending in .gz or .zip is compressed. max_bytes stops the file at about that size, for a very large one.
    wide gives every customer the shape with about 1000 attributes."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    head, between, tail = {"lines": ("", "\n", "\n"), "array": ("[", ",\n", "]\n"),
                           "wrapped": ('{"exportedAt": "2026-12-20T02:00:00Z", "entities": [', ",\n", "]}\n")}[layout]

    def body() -> Iterator[bytes]:
        size, buffer = 0, [head]
        for i, text in enumerate(records(count, day, extra, seed, wide)):
            buffer.append(between + text if i else text)
            size += len(text)
            if len(buffer) >= 500:
                yield "".join(buffer).encode()
                buffer = []
            if max_bytes and size >= max_bytes:
                break
        yield ("".join(buffer) + tail).encode()

    if path.suffix == ".zip":
        with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED, compresslevel=1) as z, \
                z.open(path.stem if path.stem.endswith(("json", "jsonl")) else path.stem + ".json", "w",
                       force_zip64=True) as fh:
            for block in body():
                fh.write(block)
    else:
        with gzip.open(path, "wb", compresslevel=1) if path.suffix == ".gz" else path.open("wb") as fh:
            for block in body():
                fh.write(block)
    return path


def write_files(out_dir: str | Path) -> dict[str, Path]:
    """The two demo exports: day 1 and day 2 of the same 300 records."""
    return {name: write_mdm(Path(out_dir) / file, day=1 if name == "day1" else 2) for name, file in FILES.items()}
