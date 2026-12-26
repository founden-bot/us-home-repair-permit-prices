#!/usr/bin/env python3
"""What it costs to repair a home in New York City after a fire, worked out from NYC Open Data.

  python3 new_york_fire_repairs.py              prints the figures by borough, and for one apartment
  python3 new_york_fire_repairs.py --save FILE  also keeps the permits it read (they hold addresses: never publish that file)

Two public tables of the City of New York, read without a key (data.cityofnewyork.us):
  rbx6-tga4  DOB NOW: Build, Approved Permits (Department of Buildings): what the work is, and what it was expected to cost
  64uk-42ks  Primary Land Use Tax Lot Output, PLUTO (Department of City Planning): what kind of building stands on the lot

A home is a building PLUTO files as a one- or two-family house (class A or B). An apartment is one that the permit names, in a walk-up, elevator, condominium
or mixed building (class C, D, R or S). Counted: the first permit for general construction or structural work since January 2024 whose words say it repairs
damage by a fire. A building counts once, with its dearest permit. Left out: renewals (the same job again), work that also enlarges, converts or legalizes
the home, a garage, a demolition or temporary supports alone, and prices under $1,000 or over $1,000,000. For apartments also left out: permits that name a second apartment, the
building's structure, its roof or its halls, since part of that price is not the apartment's.

The price is the job's cost as written when the permit was asked for. The city does not compare it with the bill.
Only the Python standard library. Written by WaterDamageRepair.Now; the figures stand on https://waterdamagerepair.now/house-fire-repair-cost#new-york.
"""
import concurrent.futures
import json
import re
import statistics
import sys
import urllib.parse
import urllib.request

DATA = "https://data.cityofnewyork.us/resource/"
SINCE, LOW, HIGH = "2024-01", 1000, 1000000
FIELDS = "issued_date, filing_reason, borough, bin, bbl, work_type, job_description, estimated_job_costs"

FIRE = re.compile(r"\bfire.{0,14}damage|damage.{0,40}\bfire|(due to|after|from|by) (a |the )?(\w+ )?fire\b|\bfire (repair|restoration|rebuild|rehab)", re.I)
NOT_FIRE = re.compile(r"(no|not) fire damage", re.I)
MORE_WORK = re.compile(r"\badditions?\b|\badd(ing)? (a |an |new )|\bextension|enlarge|expand|convert|conversion|legaliz|new (single|house|home|dwelling|building)|supersed", re.I)
NOT_THE_HOME = re.compile(r"garage only|detached garage|garage building|(repair|replace|rebuild)[^.]{0,40}(garage|shed|carport)\b|demo(lition)?( work)?s? only|interior demo\w* to|\bshor(e|ing)\b|detached structure|"
                          r"remov(e|al) (of )?(the )?existing contents|worship|church|\bstores?\b|restaurant|commercial|apartment|\bapts?\b", re.I)

UNIT = r"(?:\d{1,3}-?[A-Z]{1,2}|[A-Z]{1,2}-?\d{1,3}|\d{1,4}|[A-H])"
APARTMENT = re.compile(r"\b(?:apartment(?: unit)?|apt|unit)\b[.\s:]*(?:no\b\.?|number|#)?[\s'\"#]*(" + UNIT + r")\b(?!\s*family)", re.I)
# The next one of a list: "#5 AND #6", "112, 212 & 312".
ANOTHER = re.compile(APARTMENT.pattern + r"\s*(?:,|&|\band\b|/)+\s*(?:&|and\b)?\s*(?:apt\.?|apartment|unit)?\s*#?\s*" + UNIT + r"\b", re.I)
# "4B" or "2-S" anywhere in the words, but not "2ND" or "1ST".
UNIT_LIKE = re.compile(r"\b\d{1,2}-?(?!(?:ST|ND|RD|TH|FL|HR)\b)[A-Z]{1,2}\b", re.I)
MORE_THAN_ONE = re.compile(r"\bapts\b|apartments|\bunits\b|multiple|various|several|public|hallway|corridor|lobby|facade|roof|entire|\bstores?\b|restaurant|commercial|combin|joist|structur|illegal|adjacent|adjoining", re.I)


def ask(table, query):
    url = f"{DATA}{table}.json?" + urllib.parse.urlencode({"$query": query})
    return json.load(urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "new-york-fire-repairs/1.0"}), timeout=90))


def fetch():
    """Every permit since SINCE whose words hold a fire and damage, with the class of the building it is for."""
    rows = ask("rbx6-tga4", f"SELECT {FIELDS} WHERE issued_date >= '{SINCE}-01' AND upper(job_description) like '%FIRE%' "
                            "AND (upper(job_description) like '%DAMAG%' OR upper(job_description) like '%DUE TO%' OR upper(job_description) like '%AFTER%') LIMIT 50000")
    lot = lambda r: str(r.get("bbl") or "").split(".")[0]
    lots = sorted({lot(r) for r in rows} - {""})
    parts = [lots[i:i + 250] for i in range(0, len(lots), 250)]
    with concurrent.futures.ThreadPoolExecutor(4) as pool:
        found = [r for part in pool.map(lambda p: ask("64uk-42ks", f"SELECT bbl, bldgclass WHERE bbl in ({','.join(p)}) LIMIT 5000"), parts) for r in part]
    kind = {lot(r): r.get("bldgclass") or "" for r in found}
    return [{**r, "bldgclass": kind.get(lot(r), "")} for r in rows]


def words(r):
    return re.sub(r"\s+", " ", r.get("job_description") or "")


def cost(r):
    return float(r.get("estimated_job_costs") or 0)


def one_apartment(w):
    named = {m.upper() for m in APARTMENT.findall(w)}
    return len(named) == 1 and not ANOTHER.search(w) and not MORE_THAN_ONE.search(w) and {m.upper() for m in UNIT_LIKE.findall(w)} <= named


def jobs(rows):
    """(homes, apartments): one row per building, (month, price, borough)."""
    homes, flats = {}, {}
    for r in rows:
        w, v, kind = words(r), cost(r), (r.get("bldgclass") or "-")[0]
        if r.get("filing_reason") != "Initial Permit" or (r.get("issued_date") or "")[:7] < SINCE or not LOW <= v <= HIGH or not r.get("bin"):
            continue
        if not FIRE.search(w) or NOT_FIRE.search(w) or MORE_WORK.search(w):
            continue
        if kind in "AB" and r.get("work_type") in ("General Construction", "Structural") and not NOT_THE_HOME.search(w):
            into = homes
        elif kind in "CDRS" and r.get("work_type") == "General Construction" and one_apartment(w):
            into = flats
        else:
            continue
        job = (r["issued_date"][:7], round(v), r["borough"])
        if r["bin"] not in into or into[r["bin"]][1] < job[1]:
            into[r["bin"]] = job
    return sorted(homes.values()), sorted(flats.values())


def line(name, prices):
    low, middle, high = statistics.quantiles(prices, n=4, method="inclusive")
    return f"{name:<16}{len(prices):>5} permits   middle ${middle:>9,.0f}   half between ${low:,.0f} and ${high:,.0f}"


def main():
    rows = fetch()
    if "--save" in sys.argv:
        with open(sys.argv[sys.argv.index("--save") + 1], "w") as f:
            json.dump(rows, f)
    homes, flats = jobs(rows)
    print("Homes of one or two families")
    print(line("New York City", [p for _, p, _ in homes]))
    for b in sorted({b for *_, b in homes}):
        own = [p for _, p, x in homes if x == b]
        if len(own) > 9:
            print(line(b, own))
    print("One apartment\n" + line("New York City", [p for _, p, _ in flats]))


if __name__ == "__main__":
    main()
