"""Generate a synthetic multi-country real-estate ERP dataset into DuckDB.

Everything here is invented: names, places, prices and amounts. The layout
follows common ERP ideas (bookings as sales orders, an instalment schedule
per booking, receipts as payment entries with a document status) and the
data carries the kinds of mess real ERPs have: closed bookings that still
show outstanding, due instalments with no due date, receipts taken at
another branch, drafts and cancelled documents that must be filtered out,
and amounts in several currencies.

Deterministic: same seed, same database.
"""

import argparse
import random
from datetime import date, timedelta
from pathlib import Path

import duckdb
from faker import Faker

AS_OF = date(2026, 12, 1)  # "today" for every question in the eval set

# branch, country, currency, faker locale, base price per square metre
BRANCHES = [
    ("London", "United Kingdom", "GBP", "en_GB", 7200),
    ("Manchester", "United Kingdom", "GBP", "en_GB", 3600),
    ("New York", "United States", "USD", "en_US", 9500),
    ("Austin", "United States", "USD", "en_US", 3900),
    ("Seattle", "United States", "USD", "en_US", 5600),
    ("Berlin", "Germany", "EUR", "de_DE", 5400),
    ("Munich", "Germany", "EUR", "de_DE", 8100),
    ("Bengaluru", "India", "INR", "en_IN", 95000),
    ("Pune", "India", "INR", "en_IN", 78000),
    ("Dubai", "United Arab Emirates", "AED", "en_US", 16500),
]
RATE_TO_USD = {"USD": 1.0, "GBP": 1.27, "EUR": 1.08, "INR": 0.012, "AED": 0.2723}
UNIT_TYPES = {  # type: (price multiplier, possible areas in m2)
    "Studio": (1.10, [32, 38, 42]),
    "1 Bedroom": (1.00, [48, 55, 62]),
    "2 Bedroom": (0.95, [72, 80, 90]),
    "3 Bedroom": (0.92, [105, 118, 130]),
    "Villa": (1.05, [180, 220, 260]),
}
SCHEDULE = [  # (instalment, share of price, construction stage or None)
    ("Reservation Deposit", 0.10, None),
    ("Contract Signing", 0.15, None),
    ("Foundation", 0.15, "Foundation"),
    ("Structure", 0.15, "Structure"),
    ("Roof", 0.20, "Roof"),
    ("Interior", 0.15, "Interior"),
    ("Handover", 0.10, "Handover"),
]
MODES = ["Card", "Cheque", "Bank Transfer", "Cash"]
DESIGNATIONS = ["Sales Agent", "Senior Sales Agent", "Branch Manager"]
PROJECT_WORDS = ["Gardens", "Quarter", "Residences", "Park", "Heights", "Square", "Wharf"]

SCHEMA = """
CREATE TABLE currency_rate (
    currency VARCHAR PRIMARY KEY, rate_to_usd DOUBLE);
CREATE TABLE branch (
    name VARCHAR PRIMARY KEY, country VARCHAR, currency VARCHAR);
CREATE TABLE project (
    name VARCHAR PRIMARY KEY, project_name VARCHAR, branch VARCHAR,
    launch_date DATE);
CREATE TABLE unit (
    name VARCHAR PRIMARY KEY, project VARCHAR, unit_type VARCHAR,
    area_sqm INTEGER, price_per_sqm DECIMAL(12,2), availability VARCHAR);
CREATE TABLE employee (
    name VARCHAR PRIMARY KEY, employee_name VARCHAR, branch VARCHAR,
    designation VARCHAR, status VARCHAR, date_of_joining DATE,
    relieving_date DATE);
CREATE TABLE customer (
    name VARCHAR PRIMARY KEY, customer_name VARCHAR, phone VARCHAR,
    email VARCHAR, country VARCHAR, created_on DATE);
CREATE TABLE booking (
    name VARCHAR PRIMARY KEY, customer VARCHAR, unit VARCHAR, project VARCHAR,
    branch VARCHAR, sales_person VARCHAR, booking_date DATE, currency VARCHAR,
    grand_total DECIMAL(14,2), advance_paid DECIMAL(14,2), status VARCHAR,
    docstatus INTEGER);
CREATE TABLE payment_schedule (
    booking VARCHAR, idx INTEGER, instalment VARCHAR,
    payment_amount DECIMAL(14,2), paid_amount DECIMAL(14,2),
    outstanding DECIMAL(14,2), status VARCHAR, due_date DATE);
CREATE TABLE construction_stage (
    booking VARCHAR, stage VARCHAR, target_date DATE, completed_on DATE,
    status VARCHAR);
CREATE TABLE receipt (
    name VARCHAR PRIMARY KEY, booking VARCHAR, customer VARCHAR,
    branch VARCHAR, posting_date DATE, currency VARCHAR,
    amount DECIMAL(14,2), mode VARCHAR, docstatus INTEGER);
CREATE TABLE fund_transfer (
    name VARCHAR PRIMARY KEY, from_branch VARCHAR, to_branch VARCHAR,
    currency VARCHAR, amount DECIMAL(14,2), posting_date DATE,
    received_on DATE, status VARCHAR);
"""


def money(x):
    return round(x, 2)


def build(seed: int):
    rng = random.Random(seed)
    fakers = {}
    for _, _, _, loc, _ in BRANCHES:
        if loc not in fakers:
            f = Faker(loc)
            f.seed_instance(seed + len(fakers))
            fakers[loc] = f
    info = {b[0]: b for b in BRANCHES}
    same_country = {
        b[0]: [o[0] for o in BRANCHES if o[1] == b[1] and o[0] != b[0]]
        for b in BRANCHES}
    rows = {k: [] for k in (
        "currency_rate", "branch", "project", "unit", "employee", "customer",
        "booking", "payment_schedule", "construction_stage", "receipt",
        "fund_transfer")}

    rows["currency_rate"] = list(RATE_TO_USD.items())
    rows["branch"] = [(b[0], b[1], b[2]) for b in BRANCHES]

    # Projects and units
    pcount = 0
    for bname, _, _, loc, base in BRANCHES:
        fake = fakers[loc]
        for _ in range(rng.randint(2, 3)):
            pcount += 1
            pname = f"PROJ-{pcount:03d}"
            launch = date(2023, 1, 1) + timedelta(days=rng.randint(0, 900))
            rows["project"].append((
                pname, f"{fake.last_name()} {rng.choice(PROJECT_WORDS)}",
                bname, launch))
            for u in range(rng.randint(14, 24)):
                utype = rng.choices(list(UNIT_TYPES), weights=[2, 4, 5, 3, 1])[0]
                mult, areas = UNIT_TYPES[utype]
                rows["unit"].append([
                    f"{pname}-U{u + 1:03d}", pname, utype, rng.choice(areas),
                    money(base * mult * rng.uniform(0.92, 1.08)), "Available"])

    # Employees; a few have left, two are wrongly still Active
    ecount = 0
    branch_staff = {}
    for bname, _, _, loc, _ in BRANCHES:
        for _ in range(rng.randint(3, 5)):
            ecount += 1
            ename = f"EMP-{ecount:04d}"
            joined = date(2020, 1, 1) + timedelta(days=rng.randint(0, 1900))
            status, relieved = "Active", None
            if rng.random() < 0.15:
                status = "Left"
                relieved = joined + timedelta(days=rng.randint(120, 600))
            rows["employee"].append([ename, fakers[loc].name(), bname,
                                     rng.choice(DESIGNATIONS), status, joined,
                                     relieved])
            if status == "Active":
                branch_staff.setdefault(bname, []).append(ename)
    for e in rng.sample([e for e in rows["employee"] if e[6] is None], 2):
        e[6] = AS_OF - timedelta(days=rng.randint(20, 200))  # data error

    units_by_project = {}
    for i, u in enumerate(rows["unit"]):
        units_by_project.setdefault(u[1], []).append(i)
    project_branch = {p[0]: p[2] for p in rows["project"]}
    project_launch = {p[0]: p[3] for p in rows["project"]}

    ccount = bcount = rcount = 0
    for pname, unit_ids in units_by_project.items():
        branch = project_branch[pname]
        _, country, cur, loc, _ = info[branch]
        fake = fakers[loc]
        sold = rng.sample(unit_ids, k=int(len(unit_ids) * rng.uniform(0.55, 0.85)))
        for ui in sold:
            unit = rows["unit"][ui]
            ccount += 1
            bcount += 1
            cname = f"CUST-{ccount:05d}"
            bdate = project_launch[pname] + timedelta(days=rng.randint(10, 600))
            if bdate > AS_OF - timedelta(days=15):
                bdate = AS_OF - timedelta(days=rng.randint(15, 60))
            rows["customer"].append((
                cname, fake.name(), fake.phone_number(),
                fake.email() if rng.random() > 0.2 else None,
                country if rng.random() > 0.1 else rng.choice(
                    [b[1] for b in BRANCHES if b[1] != country]),
                bdate))
            total = money(unit[3] * float(unit[4]))
            bname_ = f"BK-{bdate.year}-{bcount:05d}"
            status = rng.choices(["Open", "Completed", "Cancelled", "Closed"],
                                 weights=[78, 7, 8, 7])[0]
            rows["booking"].append([
                bname_, cname, unit[0], pname, branch,
                rng.choice(branch_staff[branch]), bdate, cur, total, 0.0,
                status, 2 if status == "Cancelled" else 1])
            if status != "Cancelled":
                unit[5] = "Sold"

            # Construction progress, in order; some sites stall
            stalled = rng.random() < 0.12
            cursor = bdate
            stage_done, blocked = {}, False
            for _, _, stage in SCHEDULE:
                if stage is None:
                    continue
                target = cursor + timedelta(days=rng.randint(90, 160))
                done_on = cursor + timedelta(days=rng.randint(70, 200))
                ok = (not blocked and done_on <= AS_OF
                      and not (stalled and stage != "Foundation")
                      and not (stage == "Handover" and rng.random() < 0.6))
                if not ok:
                    blocked, done_on = True, None
                st = "Completed" if done_on else (
                    "In Progress" if target <= AS_OF + timedelta(days=60) else "Planned")
                rows["construction_stage"].append((bname_, stage, target, done_on, st))
                stage_done[stage] = done_on
                cursor = done_on or target

            sched = []
            for idx, (term, share, stage) in enumerate(SCHEDULE, start=1):
                if stage is None:
                    due = bdate if idx == 1 else bdate + timedelta(days=30)
                    due = due if due <= AS_OF else None
                else:
                    due = stage_done.get(stage)
                amt = money(total * share)
                sched.append([bname_, idx, term, amt, 0.0, amt,
                              "Due" if due else "Not Due", due])

            # Receipts: most pay on time, some late, some default
            payer = rng.choices(["good", "late", "defaulter"], weights=[65, 25, 10])[0]
            paid_total = 0.0
            for row in sched:
                if row[6] != "Due":
                    continue
                if payer == "good":
                    frac, delay = 1.0, rng.randint(0, 25)
                elif payer == "late":
                    frac, delay = rng.choice([1.0, 0.5, 0.0]), rng.randint(30, 150)
                else:
                    frac = 1.0 if row[1] == 1 else rng.choice([0.0, 0.0, 0.25])
                    delay = rng.randint(0, 40)
                pay = money(row[3] * frac)
                pay_date = row[7] + timedelta(days=delay)
                if pay <= 0 or pay_date > AS_OF:
                    continue
                parts = 2 if rng.random() < 0.25 else 1
                first = money(pay / parts)
                for p in range(parts):
                    rcount += 1
                    amt = first if p < parts - 1 else money(pay - first * (parts - 1))
                    rbranch = branch
                    if same_country[branch] and rng.random() < 0.08:
                        rbranch = rng.choice(same_country[branch])
                    rows["receipt"].append([
                        f"REC-{rcount:06d}", bname_, cname, rbranch,
                        pay_date + timedelta(days=p * rng.randint(1, 20)), cur,
                        amt, rng.choices(MODES, weights=[4, 2, 7, 1])[0], 1])
                    paid_total = money(paid_total + amt)
            # Drafts and cancelled receipts that must NOT count as money
            for chance, ds, back in ((0.06, 0, (1, 90)), (0.04, 2, (30, 300))):
                if rng.random() < chance:
                    rcount += 1
                    rows["receipt"].append([
                        f"REC-{rcount:06d}", bname_, cname, branch,
                        AS_OF - timedelta(days=rng.randint(*back)), cur,
                        money(total * 0.05), rng.choice(MODES), ds])

            left = paid_total  # allocate to instalments in order
            for row in sched:
                take = min(left, row[3])
                row[4] = money(take)
                row[5] = money(row[3] - take)
                left = money(left - take)
            for row in sched:  # data error: due instalment lost its date
                if row[6] == "Due" and row[1] > 2 and rng.random() < 0.05:
                    row[7] = None
            rows["booking"][-1][9] = paid_total
            rows["payment_schedule"].extend(sched)

    # Fund transfers between branches of the same country; some stuck
    pairs = [(b, o) for b in info for o in same_country[b]]
    for i in range(1, 161):
        frm, to = rng.choice(pairs)
        cur = info[frm][2]
        unit_amt = 2_000_000 if cur == "INR" else (100_000 if cur == "AED" else 25_000)
        posted = AS_OF - timedelta(days=rng.randint(1, 420))
        stuck = rng.random() < 0.12
        received = None if stuck or posted > AS_OF - timedelta(days=2) else (
            posted + timedelta(days=rng.randint(0, 6)))
        rows["fund_transfer"].append((
            f"FT-{i:05d}", frm, to, cur, money(rng.choice([1, 2, 4, 6, 10]) * unit_amt),
            posted, received, "Received" if received else "In Transit"))

    return rows


def write(rows, path: Path):
    if path.exists():
        path.unlink()
    con = duckdb.connect(str(path))
    con.execute(SCHEMA)
    for table, data in rows.items():
        if data:
            ph = ",".join("?" * len(data[0]))
            con.executemany(f"INSERT INTO {table} VALUES ({ph})", [tuple(r) for r in data])
    con.close()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--seed", type=int, default=7)
    ap.add_argument("--out", default="data/erpilot.duckdb")
    args = ap.parse_args()
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    rows = build(args.seed)
    write(rows, out)
    for t, d in rows.items():
        print(f"{t:20s} {len(d):6d}")


if __name__ == "__main__":
    main()
