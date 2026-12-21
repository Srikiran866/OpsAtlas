#!/usr/bin/env python3
"""Deterministic seed generator for the OpsAtlas operations database (T-002).

Writes ``data/sql/seed.sql`` (PostgreSQL COPY blocks) for the 11 tables defined in
``data/sql/schema.sql``. Reference data (teams, services, personas) is read from
``data/common/roles.yaml``, the single source of truth.

Determinism
-----------
* One ``random.Random(SEED)`` instance drives everything; no wall clock, no set iteration,
  no hash-dependent ordering. Running the script twice yields a byte-identical file
  (checked by sha256 in the T-002 handoff, on CPython 3.13).
* All timestamps are UTC. Data window: 2025-01-01 00:00 .. 2026-11-30 23:59:59 (SNAPSHOT).
* After generation, ``pinned_links.yaml`` (T-011, written by ``extract_pinned_links.py`` from the
  doc corpus) overwrites doc-cited facts of 50 tickets and 19 incidents. It consumes no RNG.

Every distribution choice is documented next to the code that makes it and summarised in
``data/sql/README.md``. Dependencies: stdlib + PyYAML (only to read roles.yaml).

Usage::

    python3 data/sql/seed.py            # writes data/sql/seed.sql
    python3 data/sql/seed.py --out X    # writes elsewhere
"""

from __future__ import annotations

import argparse
import math
import random
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Iterable, Sequence, TypeVar

import yaml

SEED = 20261221
UTC = timezone.utc
WINDOW_START = datetime(2025, 1, 1, tzinfo=UTC)
SNAPSHOT = datetime(2026, 11, 30, 23, 59, 59, tzinfo=UTC)
FIRST_DAY = date(2025, 1, 1)
LAST_DAY = date(2026, 11, 30)
N_DAYS = (LAST_DAY - FIRST_DAY).days + 1  # 699
ESTIMATE_FROM = date(2026, 11, 28)  # cloud bills for the last 3 days are estimates

REPO = Path(__file__).resolve().parents[2]
ROLES_YAML = REPO / "data" / "common" / "roles.yaml"
DEFAULT_OUT = Path(__file__).resolve().parent / "seed.sql"
PINNED_YAML = Path(__file__).resolve().parent / "pinned_links.yaml"  # T-011 overlay, see apply_pinned_links

T = TypeVar("T")
rng = random.Random(SEED)


# --------------------------------------------------------------------------------------
# Small helpers
# --------------------------------------------------------------------------------------
def wchoice(items: Sequence[T], weights: Sequence[float]) -> T:
    return rng.choices(items, weights=weights, k=1)[0]


def lognormal(median: float, sigma: float) -> float:
    """Lognormal with a given median (exp(mu) = median)."""
    return rng.lognormvariate(math.log(median), sigma)


def poisson(lam: float) -> int:
    """Knuth's algorithm; lam is small everywhere we use it (< 30)."""
    if lam <= 0:
        return 0
    limit = math.exp(-lam)
    k, p = 0, 1.0
    while True:
        p *= rng.random()
        if p <= limit:
            return k
        k += 1


def day(i: int) -> date:
    return FIRST_DAY + timedelta(days=i)


def at(d: date, seconds: float) -> datetime:
    return datetime(d.year, d.month, d.day, tzinfo=UTC) + timedelta(seconds=int(seconds))


def months_since_start(d: date) -> float:
    return (d - FIRST_DAY).days / 30.4375


def fmt(v: Any) -> str:
    """COPY text-format encoding."""
    if v is None:
        return r"\N"
    if isinstance(v, bool):
        return "t" if v else "f"
    if isinstance(v, datetime):
        return v.astimezone(UTC).strftime("%Y-%m-%d %H:%M:%S+00")
    if isinstance(v, date):
        return v.isoformat()
    if isinstance(v, float):
        return f"{v:.2f}"
    s = str(v)
    return s.replace("\\", "\\\\").replace("\t", "\\t").replace("\n", "\\n").replace("\r", "\\r")


def slug(s: str) -> str:
    return "".join(c if c.isalnum() else "-" for c in s.lower()).strip("-").replace("--", "-")


# Black Friday / Cyber Monday weeks (ticket and cost spikes) and deploy freezes.
BF_WEEKS = [(date(2025, 11, 27), date(2025, 12, 2)), (date(2026, 11, 26), date(2026, 11, 30))]
FREEZES = [
    (date(2025, 11, 24), date(2025, 12, 2)),
    (date(2025, 12, 22), date(2026, 1, 2)),
    (date(2026, 11, 23), date(2026, 11, 30)),
]


def in_ranges(d: date, ranges: Iterable[tuple[date, date]]) -> bool:
    return any(a <= d <= b for a, b in ranges)


# --------------------------------------------------------------------------------------
# Reference data from roles.yaml
# --------------------------------------------------------------------------------------
ROLES = yaml.safe_load(ROLES_YAML.read_text(encoding="utf-8"))
TEAMS: list[dict[str, Any]] = ROLES["teams"]
SERVICES_YAML: list[dict[str, Any]] = ROLES["services"]
PERSONAS: list[dict[str, Any]] = ROLES["personas"]
TEAM_BY_ID = {t["team_id"]: t for t in TEAMS}
SUPPORT_TEAMS = [t["team_id"] for t in TEAMS if t["kind"] == "support"]
ENG_TEAMS = [t["team_id"] for t in TEAMS if t["kind"] == "engineering"]

# Extra service attributes (columns roles.yaml leaves to us).
SERVICE_META: dict[str, dict[str, Any]] = {
    "svc_payments_api":     dict(language="Go", runtime="kubernetes", launched_on=date(2019, 3, 4), desc="Public payments API: authorise, capture, refund."),
    "svc_ledger":           dict(language="Java", runtime="kubernetes", launched_on=date(2019, 6, 17), desc="Double-entry ledger for all money movement."),
    "svc_invoice_worker":   dict(language="Python", runtime="kubernetes", launched_on=date(2020, 2, 10), desc="Generates and sends merchant invoices."),
    "svc_fraud_scorer":     dict(language="Python", runtime="kubernetes", launched_on=date(2021, 5, 3), desc="Real-time fraud risk scoring for payments."),
    "svc_payout_scheduler": dict(language="Go", runtime="serverless", launched_on=date(2020, 9, 21), desc="Schedules merchant payouts to bank rails."),
    "svc_auth":             dict(language="Go", runtime="kubernetes", launched_on=date(2018, 11, 5), desc="Login, sessions and API tokens."),
    "svc_sso_gateway":      dict(language="Java", runtime="kubernetes", launched_on=date(2021, 1, 18), desc="SAML/OIDC single sign-on for merchant staff."),
    "svc_user_profile":     dict(language="TypeScript", runtime="kubernetes", launched_on=date(2019, 1, 14), desc="Merchant user profiles and permissions."),
    "svc_mfa_sender":       dict(language="TypeScript", runtime="serverless", launched_on=date(2025, 4, 14), desc="Sends MFA codes by SMS and email (launched April 2025)."),
    "svc_order":            dict(language="Java", runtime="kubernetes", launched_on=date(2018, 9, 3), desc="Order lifecycle: create, pay, fulfil, cancel."),
    "svc_inventory_sync":   dict(language="Python", runtime="vm", launched_on=date(2019, 8, 12), desc="Syncs stock levels with merchant warehouses."),
    "svc_shipping_tracker": dict(language="Go", runtime="kubernetes", launched_on=date(2020, 4, 6), desc="Carrier tracking updates for shipments."),
    "svc_returns":          dict(language="Python", runtime="serverless", launched_on=date(2022, 3, 7), desc="Return merchandise authorisations."),
    "svc_api_gateway":      dict(language="Go", runtime="kubernetes", launched_on=date(2018, 6, 11), desc="Edge gateway: routing, rate limits, auth checks."),
    "svc_notification":     dict(language="TypeScript", runtime="kubernetes", launched_on=date(2019, 10, 28), desc="Email, webhook and in-app notifications."),
    "svc_search_indexer":   dict(language="Java", runtime="kubernetes", launched_on=date(2020, 11, 16), desc="Builds the catalogue and order search indexes."),
    "svc_reporting_etl":    dict(language="Python", runtime="managed", launched_on=date(2021, 8, 9), desc="Nightly ETL into the reporting warehouse."),
    "svc_kafka":            dict(language="Scala", runtime="vm", launched_on=date(2018, 5, 21), desc="Shared event bus (Kafka)."),
    "svc_postgres_primary": dict(language="SQL", runtime="managed", launched_on=date(2018, 5, 21), desc="Primary Postgres cluster shared by most services."),
    "svc_observability":    dict(language="Go", runtime="kubernetes", launched_on=date(2019, 2, 25), desc="Metrics, logs and tracing stack."),
}
SLO_BY_TIER = {1: 99.95, 2: 99.9, 3: 99.5}
SERVICES = [dict(s, **SERVICE_META[s["service_id"]]) for s in SERVICES_YAML]
SERVICE_BY_ID = {s["service_id"]: s for s in SERVICES}
assert len(SERVICES) == 20 and all(s["service_id"] in SERVICE_META for s in SERVICES_YAML)

# --------------------------------------------------------------------------------------
# Name pools (invented; persona names come from roles.yaml)
# --------------------------------------------------------------------------------------
FIRST = ("Aiden Amara Anouk Arjun Astrid Bea Bram Calla Cyrus Dalia Darius Edda Elio Emre Esme Farah "
         "Felix Freya Gideon Greta Hamza Hana Idris Ilse Inez Ivo Jasper Jun Kai Kalinda Kenji Lars Leila "
         "Linnea Luca Maeve Malik Marisol Mateo Mina Nadia Nikolai Noor Oren Orla Paz Quentin Rafael Ravi "
         "Rosa Sami Selma Soren Tala Teodor Uma Valentin Vera Wren Xiomara Yara Yusuf Zane Zofia").split()
LAST = ("Achterberg Adeyemi Albrecht Arkwright Bainbridge Balogun Beaumont Blackwood Calloway Castellan "
        "Corrigan Dalgleish Delacroix Drummond Eastwood Ellery Farrowby Fenwick Galbraith Greenhalgh "
        "Halloran Hartigan Hollis Ingleby Iversen Jardine Kavanagh Kettering Lachance Lindqvist Mabry "
        "Marchetti Mortimer Nakashima Netherby Oakhurst Ostrowski Pellegrino Penhaligon Quarrie Radcliffe "
        "Rasmussen Rowntree Sandoval Sheringham Silverthorne Tanaka Thistlewood Underhill Vasquez "
        "Wainwright Whitcombe Yardley Zimmerman").split()

COMPANY_A = ("Amber Aspen Atlas Beacon Birch Blue Bramble Bright Cedar Cobalt Copper Coral Crescent Crimson "
             "Delta Ember Evergreen Falcon Fern Granite Harbor Hazel Indigo Ivory Juniper Kestrel Lantern "
             "Laurel Lumen Maple Meadow Mosaic North Oak Onyx Orchid Pebble Pine Prairie Quarry Raven Ridge "
             "River Saffron Sage Silver Slate Sparrow Summit Thistle Tidal Velvet Willow Wren Zephyr").split()
COMPANY_B = ("Apparel Bakery Bikes Books Botanicals Candles Ceramics Coffee Cosmetics Crafts Cycles Denim "
             "Electronics Footwear Furniture Gadgets Garden Goods Grocers Hardware Home Jewelry Kitchen "
             "Leather Lighting Linens Market Optics Outdoor Outfitters Paper Pets Pottery Provisions Spirits "
             "Sports Studio Supply Tea Textiles Tools Toys Trading Wares Wellness Wine").split()
COMPANY_C = ["Ltd", "Inc", "Co", "LLC", "GmbH", "Pty Ltd", "SA", "BV", ""]

COUNTRIES = {
    "NA": (["US", "CA", "MX"], [78, 17, 5]),
    "EMEA": (["GB", "DE", "FR", "NL", "IE", "ES", "SE", "AE", "ZA"], [26, 20, 14, 10, 6, 8, 6, 5, 5]),
    "APAC": (["AU", "SG", "JP", "IN", "NZ"], [34, 18, 20, 20, 8]),
    "LATAM": (["BR", "AR", "CL", "CO"], [55, 18, 14, 13]),
}
CITIES = {
    "US": "Columbus", "CA": "Halifax", "MX": "Puebla", "GB": "Leeds", "DE": "Leipzig", "FR": "Lyon",
    "NL": "Utrecht", "IE": "Galway", "ES": "Valencia", "SE": "Malmo", "AE": "Sharjah", "ZA": "Durban",
    "AU": "Adelaide", "SG": "Singapore", "JP": "Fukuoka", "IN": "Pune", "NZ": "Dunedin", "BR": "Curitiba",
    "AR": "Rosario", "CL": "Valparaiso", "CO": "Medellin",
}
REGION_UTC_OFFSET = {"NA": -6, "EMEA": 1, "APAC": 8, "LATAM": -4}
STREETS = ["Market", "Harbour", "Station", "Mill", "Church", "Park", "Quay", "Orchard", "Bridge", "King"]


# --------------------------------------------------------------------------------------
# Row containers
# --------------------------------------------------------------------------------------
@dataclass
class Employee:
    employee_id: str
    full_name: str
    work_email: str
    team_id: str
    title: str
    level: str
    manager_id: str | None
    employment_type: str
    location: str
    hire_date: date
    termination_date: date | None
    salary: float | None
    bonus_target: float | None
    bank_last4: str | None
    is_persona: bool = False

    def active_on(self, d: date) -> bool:
        return self.hire_date <= d and (self.termination_date is None or d < self.termination_date)


@dataclass
class Customer:
    customer_id: str
    team_id: str
    company_name: str
    plan: str
    region: str
    country: str
    mrr: float
    signup: date
    churned: date | None
    contact_name: str
    contact_email: str
    contact_phone: str | None
    billing_address: str | None
    domain: str
    weight: float = 1.0

    def active_on(self, d: date) -> bool:
        return self.signup <= d and (self.churned is None or d < self.churned)


@dataclass
class Deployment:
    service_id: str
    environment: str
    version: str
    change_type: str
    status: str
    deployed_by: str
    started_at: datetime
    finished_at: datetime | None
    commit_sha: str | None
    lead_time_hours: float | None
    deployment_id: str = ""


@dataclass
class Incident:
    service_id: str
    severity: str
    title: str
    status: str
    started_at: datetime
    detected_at: datetime
    acknowledged_at: datetime | None
    resolved_at: datetime | None
    root_cause: str | None
    caused_by: Deployment | None
    commander_id: str | None
    customer_impact: bool
    postmortem_required: bool
    postmortem_ref: str | None = None
    incident_id: str = ""


@dataclass
class Contract:
    contract_id: str
    vendor_name: str
    category: str
    owner_team: str
    start_date: date
    end_date: date
    annual_value: float
    billing_frequency: str
    auto_renew: bool
    status: str
    terminated_on: date | None
    notice_period_days: int | None
    renewal_of: str | None
    cost_category: str = ""
    service_id: str | None = None
    usage_based: bool = False


@dataclass
class World:
    employees: list[Employee] = field(default_factory=list)
    customers: list[Customer] = field(default_factory=list)
    deployments: list[Deployment] = field(default_factory=list)
    incidents: list[Incident] = field(default_factory=list)
    tickets: list[list[Any]] = field(default_factory=list)
    shifts: list[list[Any]] = field(default_factory=list)
    contracts: list[Contract] = field(default_factory=list)
    costs: list[list[Any]] = field(default_factory=list)
    budgets: list[list[Any]] = field(default_factory=list)


# --------------------------------------------------------------------------------------
# Teams and services
# --------------------------------------------------------------------------------------
def team_rows() -> list[list[Any]]:
    rows = []
    for i, t in enumerate(TEAMS):
        rows.append([
            t["team_id"], t["name"], t["kind"], t.get("partner_eng_team"),
            f"CC-{400 + 10 * i}", "#" + t["team_id"].replace("tm_", "team-").replace("_", "-"),
            date(2018, 1, 1) + timedelta(days=37 * i),
        ])
    return rows


def service_rows() -> list[list[Any]]:
    return [[
        s["service_id"], s["name"], s["owner_team"], s["tier"], s["language"], s["runtime"],
        SLO_BY_TIER[s["tier"]], f"https://git.larkspur.example/{s['owner_team'].replace('tm_', '')}/{s['name']}",
        s["launched_on"], s["desc"],
    ] for s in SERVICES]


# --------------------------------------------------------------------------------------
# Employees
# --------------------------------------------------------------------------------------
# Headcount per team (incl. personas and leavers). Ratios mirror a ~330-person B2B SaaS:
# ~37% support, ~47% engineering, ~16% corporate.
HEADCOUNT = {
    "tm_sup_payments": 42, "tm_sup_identity": 28, "tm_sup_fulfillment": 34, "tm_sup_enterprise": 18,
    "tm_eng_payments": 38, "tm_eng_identity": 28, "tm_eng_fulfillment": 32, "tm_eng_platform": 40,
    "tm_sre": 18, "tm_finance": 22, "tm_security": 14, "tm_people": 18,
}
TITLES = {
    "support": {"L1": "Support Associate", "L2": "Support Specialist", "L3": "Senior Support Specialist",
                "L4": "Principal Support Specialist", "L5": "Support Operations Architect", "M1": "Support Manager"},
    "engineering": {"L1": "Software Engineer I", "L2": "Software Engineer II", "L3": "Senior Software Engineer",
                    "L4": "Staff Software Engineer", "L5": "Principal Engineer", "M1": "Engineering Manager"},
    "sre": {"L1": "Site Reliability Engineer I", "L2": "Site Reliability Engineer II",
            "L3": "Senior Site Reliability Engineer", "L4": "Staff Site Reliability Engineer",
            "L5": "Principal Site Reliability Engineer", "M1": "SRE Manager"},
    "finance": {"L1": "Finance Associate", "L2": "Financial Analyst", "L3": "Senior Financial Analyst",
                "L4": "FinOps Lead", "L5": "Finance Controller", "M1": "Finance Manager"},
    "security": {"L1": "Security Analyst I", "L2": "Security Analyst II", "L3": "Senior Security Engineer",
                 "L4": "Staff Security Engineer", "L5": "Principal Security Architect", "M1": "Security Manager"},
    "people": {"L1": "People Coordinator", "L2": "People Partner", "L3": "Senior People Partner",
               "L4": "Lead People Partner", "L5": "Principal People Partner", "M1": "People Operations Manager"},
}
BASE_SALARY = {"L1": 68000, "L2": 88000, "L3": 118000, "L4": 148000, "L5": 182000, "M1": 158000, "M2": 198000}
KIND_PAY = {"support": 0.68, "engineering": 1.0, "sre": 1.02, "finance": 0.9, "security": 0.97, "people": 0.82}
LOCATIONS = (["Austin, US", "Toronto, CA", "Dublin, IE", "Lisbon, PT", "Bengaluru, IN", "Remote, US"],
             [30, 14, 22, 10, 16, 8])
HIRE_YEARS = (list(range(2016, 2027)), [3, 4, 5, 6, 8, 9, 11, 13, 14, 14, 10])
PERSONA_META = {  # title/level/hire for personas (roles.yaml fixes id, name, team)
    "EMP-1001": ("L2", date(2022, 5, 9)), "EMP-1002": ("L3", date(2020, 8, 17)),
    "EMP-1003": ("L2", date(2023, 2, 6)), "EMP-1004": ("L1", date(2024, 6, 3)),
    "EMP-1005": ("L3", date(2021, 11, 15)), "EMP-2001": ("L3", date(2021, 3, 1)),
    "EMP-2002": ("L4", date(2019, 9, 23)), "EMP-3001": ("L3", date(2020, 1, 13)),
    "EMP-3002": ("L2", date(2023, 9, 4)),
}


def title_family(team_id: str) -> str:
    kind = TEAM_BY_ID[team_id]["kind"]
    if team_id == "tm_sre":
        return "sre"
    if team_id == "tm_security":
        return "security"
    if team_id == "tm_people":
        return "people"
    return kind if kind in ("support", "engineering", "finance") else "people"


def gen_employees(w: World) -> None:
    used_names: list[str] = [p["name"] for p in PERSONAS]
    used_emails: dict[str, int] = {}
    next_id = 5001

    def email_for(name: str) -> str:
        base = name.lower().replace(" ", ".").replace("-", "")
        n = used_emails.get(base, 0)
        used_emails[base] = n + 1
        return f"{base}{n + 1 if n else ''}@larkspur.example"

    def new_name() -> str:
        while True:
            nm = f"{rng.choice(FIRST)} {rng.choice(LAST)}"
            if nm not in used_names:
                used_names.append(nm)
                return nm

    def pay(level: str, fam: str, etype: str) -> tuple[float | None, float | None, str | None]:
        if etype == "contractor":  # contractors are paid via vendor invoices: NULL comp fields
            return None, None, None
        sal = round(BASE_SALARY[level] * KIND_PAY[fam] * lognormal(1.0, 0.08), -2)
        if level.startswith("M"):
            bonus = rng.uniform(0.15, 0.25)
        elif level in ("L4", "L5"):
            bonus = rng.uniform(0.10, 0.15)
        else:
            bonus = rng.uniform(0.05, 0.10)
        return float(sal), round(bonus, 3), f"{rng.randrange(10000):04d}"

    personas_by_team: dict[str, list[dict[str, Any]]] = {}
    for p in PERSONAS:
        personas_by_team.setdefault(p["team_id"], []).append(p)

    for team_id, n in HEADCOUNT.items():
        fam = title_family(team_id)
        team_name = TEAM_BY_ID[team_id]["name"]
        members: list[Employee] = []
        # Head of team (M2), hired early, never terminated.
        nm = new_name()
        head = Employee(f"EMP-{next_id}", nm, email_for(nm), team_id, f"Head of {team_name}", "M2", None,
                        "full_time", wchoice(*LOCATIONS), date(rng.randint(2016, 2020), rng.randint(1, 12), rng.randint(1, 28)),
                        None, *pay("M2", fam, "full_time"))
        next_id += 1
        members.append(head)
        n_m1 = max(1, n // 12)
        managers: list[Employee] = []
        for _ in range(n_m1):
            nm = new_name()
            e = Employee(f"EMP-{next_id}", nm, email_for(nm), team_id, TITLES[fam]["M1"], "M1", head.employee_id,
                         "full_time", wchoice(*LOCATIONS), date(rng.randint(2017, 2022), rng.randint(1, 12), rng.randint(1, 28)),
                         None, *pay("M1", fam, "full_time"))
            next_id += 1
            managers.append(e)
            members.append(e)
        for p in personas_by_team.get(team_id, []):
            level, hired = PERSONA_META[p["employee_id"]]
            title = TITLES[fam][level]
            if p["persona_id"] == "sre_02":
                title = "Staff Site Reliability Engineer (embedded)"
            e = Employee(p["employee_id"], p["name"], email_for(p["name"]), team_id, title, level,
                         managers[0].employee_id, "full_time", "Dublin, IE" if p["role"] != "support_agent" else wchoice(*LOCATIONS),
                         hired, None, *pay(level, fam, "full_time"), is_persona=True)
            members.append(e)
        while len(members) < n:
            level = wchoice(["L1", "L2", "L3", "L4", "L5"], [10, 30, 32, 20, 8])
            etype = "contractor" if rng.random() < 0.06 else "full_time"
            yr = wchoice(*HIRE_YEARS)
            hired = date(yr, rng.randint(1, 10 if yr == 2026 else 12), rng.randint(1, 28))
            term = None
            # ~9% leavers: tenure at least 90 days, leaving before the snapshot.
            if rng.random() < 0.09:
                lo = max(hired + timedelta(days=90), date(2023, 1, 1))
                if lo < date(2026, 11, 20):
                    term = lo + timedelta(days=rng.randrange((date(2026, 11, 20) - lo).days))
            nm = new_name()
            e = Employee(f"EMP-{next_id}", nm, email_for(nm), team_id, TITLES[fam][level], level,
                         rng.choice(managers).employee_id, etype, wchoice(*LOCATIONS), hired, term,
                         *pay(level, fam, etype))
            next_id += 1
            members.append(e)
        w.employees.extend(members)

    # Deliberate ambiguity: two different people named "Sam Ellery" (engineering and finance).
    for team_id in ("tm_eng_payments", "tm_finance"):
        e = next(x for x in w.employees if x.team_id == team_id and x.level == "L3" and not x.is_persona)
        e.full_name = "Sam Ellery"
        e.work_email = email_for("Sam Ellery")


def emp_pool(w: World, team_id: str, d: date, levels: tuple[str, ...] | None = None) -> list[Employee]:
    return [e for e in w.employees if e.team_id == team_id and e.active_on(d)
            and (levels is None or e.level in levels)]


# --------------------------------------------------------------------------------------
# Customers
# --------------------------------------------------------------------------------------
def gen_customers(w: World, n: int = 2000) -> None:
    names: dict[str, bool] = {}
    contact_names: list[str] = []
    forced_teams = SUPPORT_TEAMS  # CUS-00001..00004: one per support team (RLS check rows)
    for i in range(1, n + 1):
        if i <= len(forced_teams):
            team = forced_teams[i - 1]
            plan = "enterprise" if team == "tm_sup_enterprise" else "growth"
        else:
            # Plan mix: starter 55%, growth 35%, enterprise 10% (typical SMB-heavy B2B base).
            plan = wchoice(["starter", "growth", "enterprise"], [55, 35, 10])
            if plan == "enterprise":
                team = "tm_sup_enterprise"
            else:  # primary product line decides the support team
                team = wchoice(["tm_sup_payments", "tm_sup_fulfillment", "tm_sup_identity"], [45, 32, 23])
        while True:
            cname = f"{rng.choice(COMPANY_A)} {rng.choice(COMPANY_B)}"
            suffix = rng.choice(COMPANY_C)
            full = f"{cname} {suffix}".strip()
            if full not in names:
                names[full] = True
                break
        domain = slug(cname) + ".example"
        region = wchoice(["NA", "EMEA", "APAC", "LATAM"], [45, 33, 16, 6])
        country = wchoice(*COUNTRIES[region])
        # Signups grow over time; long-tenured customers exist from 2018.
        yr = wchoice(list(range(2018, 2027)), [4, 6, 9, 11, 13, 15, 17, 14, 11])
        signup = date(yr, rng.randint(1, 11 if yr == 2026 else 12), rng.randint(1, 28))
        if i <= len(forced_teams):
            signup = date(2021, 3, 1) + timedelta(days=90 * i)
        churned = None
        # ~14% churn, at least 90 days after signup; some churn before the window (no tickets).
        if i > len(forced_teams) and rng.random() < 0.14:
            lo = signup + timedelta(days=90)
            if lo < date(2026, 11, 20):
                churned = lo + timedelta(days=rng.randrange((date(2026, 11, 20) - lo).days))
        mrr = {"starter": lognormal(290, 0.5), "growth": lognormal(2400, 0.55), "enterprise": lognormal(21000, 0.6)}[plan]
        while True:
            cn = f"{rng.choice(FIRST)} {rng.choice(LAST)}"
            if cn not in contact_names:
                contact_names.append(cn)
                break
        email = f"{cn.split()[0].lower()}.{cn.split()[1].lower()}@{domain}"
        phone_null = {"starter": 0.35, "growth": 0.18, "enterprise": 0.05}[plan]
        phone = None if rng.random() < phone_null else _phone(region)
        addr = None if rng.random() < {"starter": 0.15, "growth": 0.04, "enterprise": 0.0}[plan] else \
            f"{rng.randint(1, 980)} {rng.choice(STREETS)} Street, {CITIES[country]}, {country}"
        c = Customer(f"CUS-{i:05d}", team, full, plan, region, country, round(mrr, 2), signup, churned,
                     cn, email, phone, addr, domain)
        # Ticket propensity: Pareto(alpha=1.16) gives the classic 80/20 skew; bigger plans file more.
        c.weight = min(rng.paretovariate(1.16), 60.0) * {"starter": 0.7, "growth": 1.2, "enterprise": 2.5}[plan]
        w.customers.append(c)


def _phone(region: str) -> str:
    # Fictional number ranges only (NANP 555-01xx, UK Ofcom drama range, AU 0491 570 xxx).
    if region in ("NA", "LATAM"):
        return f"+1 555 01{rng.randrange(100):02d}"
    if region == "EMEA":
        return f"+44 20 7946 0{rng.randrange(1000):03d}"
    return f"+61 491 570 {rng.randrange(1000):03d}"


# --------------------------------------------------------------------------------------
# Deployments
# --------------------------------------------------------------------------------------
# Production deploys per week at full rate (before PROD_SCALE). Busy edge/API services deploy most.
PROD_RATE = {
    "svc_api_gateway": 9, "svc_payments_api": 8, "svc_order": 7, "svc_auth": 5, "svc_notification": 5,
    "svc_search_indexer": 4, "svc_user_profile": 4, "svc_fraud_scorer": 4, "svc_inventory_sync": 4,
    "svc_ledger": 3, "svc_invoice_worker": 3, "svc_shipping_tracker": 3, "svc_sso_gateway": 2.5,
    "svc_reporting_etl": 2.5, "svc_payout_scheduler": 2, "svc_mfa_sender": 2, "svc_observability": 2,
    "svc_returns": 1, "svc_kafka": 0.8, "svc_postgres_primary": 0.5,
}
PROD_SCALE = 0.54  # tuned so production ~3.9k and total deployments ~7k
WEEKDAY_DEPLOY = [1.1, 1.15, 1.1, 1.05, 0.55, 0.03, 0.02]  # Mon..Sun; Friday light, weekend hotfix only


def gen_deployments(w: World) -> None:
    deploys: list[Deployment] = []
    for s in SERVICES:
        sid = s["service_id"]
        ver = [rng.randint(1, 4), rng.randint(0, 20), rng.randint(0, 9)]
        cfg_n = 0
        for i in range(N_DAYS):
            d = day(i)
            if d < s["launched_on"]:
                continue
            growth = 0.9 + 0.2 * i / N_DAYS
            lam = PROD_RATE[sid] * PROD_SCALE / 5 * WEEKDAY_DEPLOY[d.weekday()] * growth
            frozen = in_ranges(d, FREEZES)
            if frozen:
                lam *= 0.15
            for _ in range(poisson(lam)):
                ct = "hotfix" if frozen or d.weekday() >= 5 else wchoice(
                    ["feature", "bugfix", "config", "dependency", "hotfix"], [40, 30, 15, 10, 5])
                if ct == "feature":
                    ver = [ver[0], ver[1] + 1, 0]
                elif ct != "config":
                    ver = [ver[0], ver[1], ver[2] + 1]
                if ct == "config":
                    cfg_n += 1
                version = f"{ver[0]}.{ver[1]}.{ver[2]}" + (f"+cfg{cfg_n}" if ct == "config" else "")
                hour = min(23.5, max(7.0, rng.gauss(15.5, 3.0)))
                start = at(d, hour * 3600 + rng.randrange(1800))
                # Failure / rollback base rates 3% / 3.5%; risky change types are worse.
                p_fail = {"hotfix": 0.05, "feature": 0.035, "config": 0.03}.get(ct, 0.025)
                p_rb = {"feature": 0.045, "config": 0.05, "hotfix": 0.04}.get(ct, 0.025)
                r = rng.random()
                status = "failed" if r < p_fail else "rolled_back" if r < p_fail + p_rb else "succeeded"
                dur = {"failed": lognormal(6, 0.5), "rolled_back": lognormal(25, 0.5)}.get(status, lognormal(11, 0.5))
                fin: datetime | None = start + timedelta(minutes=dur)
                if fin > SNAPSHOT:
                    status, fin = "in_progress", None
                deployer = _deployer(w, s["owner_team"], d)
                sha = None if ct == "config" else "%012x" % rng.getrandbits(48)
                lead = None if ct == "config" else round(lognormal(2.5 if ct == "hotfix" else 22, 0.9), 2)
                prod = Deployment(sid, "production", version, ct, status, deployer, start, fin, sha, lead)
                deploys.append(prod)
                # 85% of normal and 30% of hotfix prod deploys went through staging 1-30h before.
                if rng.random() < (0.30 if ct == "hotfix" else 0.85):
                    sstart = start - timedelta(hours=rng.uniform(1, 30))
                    if sstart >= WINDOW_START:
                        r2 = rng.random()
                        sstat = "failed" if r2 < 0.08 else "rolled_back" if r2 < 0.10 else "succeeded"
                        deploys.append(Deployment(sid, "staging", version, ct, sstat,
                                                  _staging_deployer(w, deployer, sstart.date()), sstart,
                                                  sstart + timedelta(minutes=lognormal(8, 0.5)), sha, None))
    # Planted: one hotfix still in progress at the snapshot (status in_progress, finished_at NULL).
    eng = emp_pool(w, "tm_eng_payments", LAST_DAY, ("L3", "L4"))[0]
    deploys.append(Deployment("svc_payments_api", "production", "9.9.9-hotfix", "hotfix", "in_progress",
                              eng.employee_id, datetime(2026, 11, 30, 23, 41, 7, tzinfo=UTC), None,
                              "%012x" % rng.getrandbits(48), 1.75))
    deploys.sort(key=lambda x: (x.started_at, x.service_id, x.environment))
    for n, dep in enumerate(deploys, 1):
        dep.deployment_id = f"DEP-{n:05d}"
    w.deployments = deploys


def _staging_deployer(w: World, prod_deployer: str, d: date) -> str:
    """The prod deployer also runs the staging deploy, unless they were not yet employed on the
    staging date (staging can be up to 30 h earlier, i.e. before a hire date). Then the
    lowest-id active colleague in the same team takes it. No RNG is consumed, so the rest of the
    stream (and every linked ticket / incident row) is unchanged (T-002 review r1, B3)."""
    emp = next(e for e in w.employees if e.employee_id == prod_deployer)
    if emp.active_on(d):
        return prod_deployer
    pool = sorted(emp_pool(w, emp.team_id, d, ("L2", "L3", "L4", "L5", "M1")) or emp_pool(w, emp.team_id, d),
                  key=lambda e: e.employee_id)
    return pool[0].employee_id


def _deployer(w: World, owner_team: str, d: date) -> str:
    # 10% of deploys are run by SRE (infra changes), the rest by the owning team.
    team = "tm_sre" if rng.random() < 0.10 else owner_team
    pool = emp_pool(w, team, d, ("L2", "L3", "L4", "L5", "M1")) or emp_pool(w, team, d)
    return rng.choice(pool).employee_id


# --------------------------------------------------------------------------------------
# Incidents
# --------------------------------------------------------------------------------------
# Spontaneous (non-deploy) incidents per service per week. inventory-sync is the noisy
# legacy VM service (long tail); managed/shared infra is quieter but higher severity.
INCIDENT_RATE = {sid: 0.33 for sid in SERVICE_META}
INCIDENT_RATE.update({"svc_inventory_sync": 1.1, "svc_search_indexer": 0.5, "svc_notification": 0.45,
                      "svc_api_gateway": 0.4, "svc_payments_api": 0.38, "svc_returns": 0.12,
                      "svc_postgres_primary": 0.18, "svc_kafka": 0.22, "svc_mfa_sender": 0.3})
SEV_RANDOM = (["sev1", "sev2", "sev3", "sev4"], [2.5, 11, 35, 51.5])
SEV_DEPLOY = (["sev1", "sev2", "sev3", "sev4"], [5, 20, 45, 30])
DETECT_MIN = {"sev1": 3, "sev2": 5, "sev3": 12, "sev4": 40}
ACK_MIN = {"sev1": 2, "sev2": 4, "sev3": 10, "sev4": 30}
MTTR_H = {"sev1": 1.6, "sev2": 3.2, "sev3": 7, "sev4": 20}
IMPACT_P = {"sev1": 1.0, "sev2": 0.85, "sev3": 0.3, "sev4": 0.05}
TITLES_BY_CAUSE = {
    "deployment": ["Error rate increase after deploy {v} of {s}", "{s} {v} regression: elevated 5xx", "Rollback of {s} {v} after failed health checks"],
    "config_change": ["Bad config push to {s} ({v})", "{s} misrouting after config change {v}"],
    "capacity": ["{s} saturation: CPU throttling", "{s} latency spike under peak load", "{s} queue backlog growing"],
    "dependency": ["{s} timeouts calling upstream provider", "{s} degraded: third-party API errors"],
    "infrastructure": ["{s} node failures in zone b", "{s} disk pressure on primary hosts", "{s} network packet loss"],
    "data": ["{s} processing malformed records", "{s} duplicate events detected"],
    "unknown": ["Intermittent 5xx on {s}", "{s} elevated latency (cause unclear)"],
}


def gen_incidents(w: World) -> None:
    incs: list[Incident] = []
    # (a) deployment-caused: 55% of production rollbacks and 5% of successful deploys (latent bug).
    for dep in w.deployments:
        if dep.environment != "production" or dep.status in ("in_progress", "failed"):
            continue
        p = 0.55 if dep.status == "rolled_back" else 0.05
        if rng.random() < p:
            lag = rng.uniform(5, 90) * 60 if dep.status == "rolled_back" else rng.uniform(1, 30) * 3600
            start = dep.started_at + timedelta(seconds=lag)
            if start > SNAPSHOT - timedelta(minutes=30):
                continue
            sev = wchoice(*SEV_DEPLOY)
            if SERVICE_BY_ID[dep.service_id]["tier"] == 3 and sev == "sev1":
                sev = "sev2"
            cause = "config_change" if dep.change_type == "config" else "deployment"
            incs.append(_incident(w, dep.service_id, sev, start, cause, dep))
    # (b) spontaneous incidents.
    for s in SERVICES:
        sid = s["service_id"]
        for i in range(N_DAYS):
            d = day(i)
            if d < s["launched_on"]:
                continue
            for _ in range(poisson(INCIDENT_RATE[sid] / 7)):
                sev = wchoice(*SEV_RANDOM)
                if s["tier"] == 3 and sev == "sev1":
                    sev = "sev2"
                start = at(d, rng.randrange(86400))
                if start > SNAPSHOT - timedelta(minutes=30):
                    continue
                cause = wchoice(["capacity", "dependency", "infrastructure", "data", "unknown"], [30, 25, 20, 10, 15])
                incs.append(_incident(w, sid, sev, start, cause, None))
    # Planted story: runaway re-index on search-indexer (matches the March 2026 cost spike).
    incs.append(_incident(w, "svc_search_indexer", "sev2", datetime(2026, 3, 10, 14, 22, 0, tzinfo=UTC), "capacity", None,
                          title="search-indexer runaway reindex job saturating cluster", force_resolve_h=9.5))
    incs.sort(key=lambda x: (x.started_at, x.service_id))
    pm_n: dict[int, int] = {}
    for n, inc in enumerate(incs, 1):
        inc.incident_id = f"INC-{n:04d}"
    # Postmortems: 92% of required ones written if resolved >10 days before snapshot.
    for inc in sorted([x for x in incs if x.resolved_at is not None], key=lambda x: (x.resolved_at, x.incident_id)):
        assert inc.resolved_at is not None
        if inc.postmortem_required and inc.resolved_at < SNAPSHOT - timedelta(days=10) and rng.random() < 0.92:
            y = inc.resolved_at.year
            pm_n[y] = pm_n.get(y, 0) + 1
            inc.postmortem_ref = f"PM-{y}-{pm_n[y]:03d}"
    w.incidents = incs


def _incident(w: World, sid: str, sev: str, start: datetime, cause: str, dep: Deployment | None,
              title: str | None = None, force_resolve_h: float | None = None) -> Incident:
    s = SERVICE_BY_ID[sid]
    detected = start + timedelta(minutes=lognormal(DETECT_MIN[sev], 0.8))
    ack: datetime | None = detected + timedelta(minutes=lognormal(ACK_MIN[sev], 0.7))
    if sev == "sev4" and rng.random() < 0.2:
        ack = None  # auto-resolved alert nobody acknowledged
    res: datetime | None = detected + timedelta(hours=force_resolve_h or lognormal(MTTR_H[sev], 1.0))
    if sev == "sev4" and force_resolve_h is None and rng.random() < 0.02:
        res = None  # long-lived "known issue"
    if res is not None and res > SNAPSHOT:
        res = None
    if ack is not None and res is not None and ack > res:
        # ack and res are drawn independently; never acknowledge after resolution. Clamp ack
        # (not res, so resolved_at stays as the doc corpus cites it) to 90% of the way from
        # detection to resolution. No RNG is consumed (T-002 review r1, B4).
        ack = detected + (res - detected) * 0.9
    if res is None:
        status = "investigating" if ack is None or SNAPSHOT - start < timedelta(hours=2) else "monitoring"
        root: str | None = None
    else:
        status = "resolved"
        # root_cause NULL = not yet analysed. Recent incidents are often still un-analysed.
        p_null = 0.6 if res > SNAPSHOT - timedelta(days=30) else 0.04
        root = None if (dep is None and rng.random() < p_null) else cause
    d = start.date()
    commander = None
    if sev in ("sev1", "sev2") or (sev == "sev3" and rng.random() < 0.6) or (sev == "sev4" and rng.random() < 0.1):
        team = "tm_sre" if rng.random() < 0.5 else s["owner_team"]
        pool = emp_pool(w, team, d, ("L3", "L4", "L5", "M1")) or emp_pool(w, team, d)
        commander = rng.choice(pool).employee_id
    impact = rng.random() < IMPACT_P[sev]
    pm_req = sev in ("sev1", "sev2") or (sev == "sev3" and impact and rng.random() < 0.2)
    if title is None:
        title = rng.choice(TITLES_BY_CAUSE[cause]).format(s=s["name"], v=dep.version if dep else "")
    return Incident(sid, sev, title, status, start, detected, ack, res, root, dep, commander, impact, pm_req)


# --------------------------------------------------------------------------------------
# Tickets
# --------------------------------------------------------------------------------------
CATEGORIES: dict[str, list[tuple[str, str | None, list[str]]]] = {
    "tm_sup_payments": [
        ("payment_failure", "svc_payments_api", ["Card payments declined for some customers", "Checkout payments failing with error PAY-402", "Payment stuck in authorising state"]),
        ("refund", "svc_payments_api", ["Refund not received by shopper", "Partial refund shows wrong amount", "Cannot issue refund from dashboard"]),
        ("payout_delay", "svc_payout_scheduler", ["Payout delayed by two days", "Missing payout for last week", "Payout amount lower than expected"]),
        ("chargeback", "svc_fraud_scorer", ["Dispute raised on legitimate order", "Chargeback evidence upload failing", "Too many orders flagged as fraud"]),
        ("invoice_error", "svc_invoice_worker", ["Invoice shows wrong tax rate", "Monthly invoice not generated", "Duplicate invoice sent"]),
        ("reconciliation", "svc_ledger", ["Ledger balance does not match bank statement", "Settlement report missing transactions"]),
    ],
    "tm_sup_identity": [
        ("login_issue", "svc_auth", ["Staff cannot log in to dashboard", "Login loop after password reset", "Session expires immediately"]),
        ("sso_config", "svc_sso_gateway", ["SAML assertion rejected", "Need help configuring Okta-style SSO", "SSO users missing roles"]),
        ("mfa_problem", "svc_mfa_sender", ["MFA code never arrives by SMS", "Lost MFA device", "MFA email code expired too fast"]),
        ("profile_update", "svc_user_profile", ["Cannot change account owner email", "Profile changes not saving"]),
        ("user_management", "svc_user_profile", ["Remove access for departed employee", "Bulk invite of staff users failing", "Wrong permissions for new user"]),
    ],
    "tm_sup_fulfillment": [
        ("order_status", "svc_order", ["Order stuck in processing", "Order shows paid but not released", "Cannot cancel order"]),
        ("shipping_delay", "svc_shipping_tracker", ["Tracking not updating for shipment", "Carrier status wrong on order", "Shipment marked delivered but not received"]),
        ("inventory_mismatch", "svc_inventory_sync", ["Stock levels out of sync with warehouse", "Oversold item due to stale inventory", "Inventory sync job failing overnight"]),
        ("return_request", "svc_returns", ["Return label not generated", "Return approved but refund pending"]),
    ],
    "tm_sup_enterprise": [
        ("api_errors", "svc_api_gateway", ["Intermittent 502 from API", "Rate limit hit below contracted quota", "API latency above SLA"]),
        ("integration", "svc_api_gateway", ["ERP integration rejecting orders", "OAuth client credentials failing"]),
        ("webhook_delivery", "svc_notification", ["Webhooks delayed by hours", "Webhook signature validation failing", "Missing order.created webhooks"]),
        ("reporting", "svc_reporting_etl", ["Daily report missing yesterday's data", "Export to warehouse incomplete"]),
        ("search_issue", "svc_search_indexer", ["New products not appearing in search", "Search results stale"]),
        ("sla_review", None, ["Quarterly SLA review request", "Request SLA credit for downtime"]),
    ],
}
COMMON_CATS: list[tuple[str, str | None, list[str]]] = [
    ("billing_question", None, ["Question about latest bill", "Upgrade plan pricing", "Update billing contact"]),
    ("how_to", None, ["How do I export orders?", "How to add a new store", "Where can I find API keys?"]),
    ("feature_request", None, ["Feature request: bulk edit", "Request: more granular roles", "Request: dark mode for dashboard"]),
    ("account_change", None, ["Change company legal name", "Close one of our sub-accounts", "Transfer account ownership"]),
]
PRIO = ["low", "normal", "high", "urgent"]
PRIO_W = {"default": [35, 46, 15, 4], "tm_sup_enterprise": [20, 45, 25, 10], "incident": [0, 10, 55, 35]}
FRT_H = {"urgent": 0.3, "high": 1.2, "normal": 4, "low": 9}
RES_H = {"urgent": 5, "high": 16, "normal": 32, "low": 70}
HOUR_W = [1, 1, 1, 1, 1, 2, 4, 8, 14, 16, 16, 15, 13, 14, 15, 14, 12, 9, 6, 4, 3, 2, 2, 1]
WEEKDAY_TKT = [1.15, 1.1, 1.05, 1.0, 0.9, 0.35, 0.3]
BASE_TICKETS = 11500


def ticket_day_weight(d: date, team: str) -> float:
    i = (d - FIRST_DAY).days
    wgt = (1 + 0.30 * i / N_DAYS) * WEEKDAY_TKT[d.weekday()]  # +30% growth over the window
    if in_ranges(d, BF_WEEKS) and team in ("tm_sup_payments", "tm_sup_fulfillment"):
        wgt *= 1.6
    if (d.month, d.day) in ((12, 24), (12, 25), (12, 26), (1, 1)):
        wgt *= 0.4
    return wgt


def gen_tickets(w: World) -> None:
    raw: list[dict[str, Any]] = []
    # Customer selection weight = propensity x share of the window the customer was active.
    act_w = []
    for c in w.customers:
        lo = max(c.signup, FIRST_DAY)
        hi = min(c.churned - timedelta(days=1) if c.churned else LAST_DAY, LAST_DAY)
        act_w.append(c.weight * max(0, (hi - lo).days + 1) / N_DAYS)
    for _ in range(BASE_TICKETS):
        c = wchoice(w.customers, act_w)
        while True:  # rejection-sample a creation day within the customer's active span
            d = day(rng.randrange(N_DAYS))
            if c.active_on(d) and rng.random() < ticket_day_weight(d, c.team_id) / 2.0:
                break
        local_h = wchoice(list(range(24)), HOUR_W)
        created = at(d, (local_h - REGION_UTC_OFFSET[c.region]) * 3600 + rng.randrange(3600))
        if not (WINDOW_START <= created <= SNAPSHOT - timedelta(minutes=5)):
            created = at(d, 12 * 3600 + rng.randrange(3600))
        cats = CATEGORIES[c.team_id]
        cat = rng.choice(cats) if rng.random() < 0.7 else rng.choice(COMMON_CATS)
        prio = wchoice(PRIO, PRIO_W.get(c.team_id, PRIO_W["default"]))
        raw.append(dict(c=c, created=created, cat=cat, prio=prio, incident=None))

    # Incident-driven tickets: customer-impacting incidents produce bursts on the partner support team(s).
    partner = {t["partner_eng_team"]: t["team_id"] for t in TEAMS if t.get("partner_eng_team")}
    by_team: dict[str, list[tuple[Customer, float]]] = {t: [] for t in SUPPORT_TEAMS}
    for c, aw in zip(w.customers, act_w):
        by_team[c.team_id].append((c, c.weight))
    for inc in w.incidents:
        if not inc.customer_impact:
            continue
        n = {"sev1": rng.randint(15, 40), "sev2": rng.randint(5, 12), "sev3": rng.randint(1, 4), "sev4": rng.randint(0, 2)}[inc.severity]
        owner = SERVICE_BY_ID[inc.service_id]["owner_team"]
        end = (inc.resolved_at or SNAPSHOT) + timedelta(hours=2)
        end = min(end, SNAPSHOT - timedelta(minutes=1))
        span = max(60.0, (end - inc.started_at).total_seconds())
        for _ in range(n):
            team = partner.get(owner) or rng.choice(SUPPORT_TEAMS)  # SRE-owned infra hits everyone
            created = inc.started_at + timedelta(seconds=rng.uniform(120, span))
            if created > SNAPSHOT - timedelta(minutes=1):
                continue
            cands = [(c, cw) for c, cw in by_team[team] if c.active_on(created.date())]
            c = wchoice([x[0] for x in cands], [x[1] for x in cands])
            svc_cats = [x for x in CATEGORIES[team] if x[1] == inc.service_id] or CATEGORIES[team]
            cat = rng.choice(svc_cats)
            raw.append(dict(c=c, created=created, cat=cat, prio=wchoice(PRIO, PRIO_W["incident"]), incident=inc))

    raw.sort(key=lambda r: (r["created"], r["c"].customer_id))
    for n, r in enumerate(raw, 1):
        w.tickets.append(_ticket_row(w, n, r))


def _ticket_row(w: World, n: int, r: dict[str, Any]) -> list[Any]:
    c: Customer = r["c"]
    created: datetime = r["created"]
    prio: str = r["prio"]
    cat_name, svc, subjects = r["cat"]
    inc: Incident | None = r["incident"]
    if inc is not None:
        svc = inc.service_id
    subject = rng.choice(subjects)
    channel = wchoice(["email", "chat", "web", "phone"], [44, 31, 15, 10])
    if channel == "phone" and rng.random() < 0.6:
        req = None  # logged from a call, no email captured
    elif rng.random() < 0.65:
        req = c.contact_email
    else:
        req = f"{rng.choice(FIRST).lower()}.{rng.choice(LAST).lower()}@{c.domain}"
    frt_h = lognormal(FRT_H[prio], 0.9)
    res_h = max(frt_h + 0.1, lognormal(RES_H[prio], 1.0))
    stuck = rng.random() < 0.012  # long-tail backlog: never resolved regardless of age
    first = created + timedelta(hours=frt_h)
    resolved: datetime | None = created + timedelta(hours=res_h)
    if first > SNAPSHOT:
        first_v: datetime | None = None
    else:
        first_v = first
    if stuck or (resolved is not None and resolved > SNAPSHOT):
        resolved = None
    if resolved is None:
        status = "pending" if (first_v is not None and rng.random() < 0.4) else "open"
    else:
        status = "closed" if resolved <= SNAPSHOT - timedelta(days=4) else "solved"
    csat = None
    reopened = 0
    if resolved is not None:
        if rng.random() < 0.28:  # survey response rate
            slow = res_h > 4 * RES_H[prio]
            csat = wchoice([1, 2, 3, 4, 5], [25, 12, 15, 20, 28] if slow else [10, 5, 8, 20, 57])
        reopened = wchoice([0, 1, 2, 3], [920, 65, 12, 3])
    assignee = None
    if not (status == "open" and rng.random() < 0.35):
        pool = [e for e in w.employees if e.team_id == c.team_id and e.active_on(created.date())
                and e.level in ("L1", "L2", "L3", "L4", "L5")]
        weights = [3.0 if e.is_persona else 1.0 for e in pool]  # personas carry a visible queue
        assignee = wchoice(pool, weights).employee_id
    return [f"TKT-{n:06d}", c.team_id, c.customer_id, req, subject, cat_name, prio, status, channel, svc,
            inc.incident_id if inc else None, assignee, created, first_v, resolved, csat, reopened]


# --------------------------------------------------------------------------------------
# On-call
# --------------------------------------------------------------------------------------
def gen_oncall(w: World) -> None:
    start0 = datetime(2024, 12, 30, 9, 0, tzinfo=UTC)  # Monday handoff 09:00 UTC
    weeks = (SNAPSHOT - start0).days // 7 + 1  # last shift starts 2026-11-30 (current shift)
    team_services = {t: [s["service_id"] for s in SERVICES if s["owner_team"] == t] for t in ENG_TEAMS}
    incs_by_team: dict[str, list[Incident]] = {t: [] for t in ENG_TEAMS}
    for inc in w.incidents:
        incs_by_team[SERVICE_BY_ID[inc.service_id]["owner_team"]].append(inc)
    shift_id = 0
    rows: list[list[Any]] = []
    for team in ENG_TEAMS:
        order = [e for e in w.employees if e.team_id == team and e.employment_type == "full_time"
                 and e.level in ("L2", "L3", "L4", "L5")]
        rng.shuffle(order)
        for wk in range(weeks):
            s = start0 + timedelta(days=7 * wk)
            e_ = s + timedelta(days=7)
            elig = [e for e in order if e.active_on(s.date()) and e.active_on(e_.date() - timedelta(days=1))]
            prim = elig[wk % len(elig)]
            sec = elig[(wk + len(elig) // 2) % len(elig)]
            if sec is prim:
                sec = elig[(wk + 1) % len(elig)]
            for rot, person in (("primary", prim), ("secondary", sec)):
                pieces: list[tuple[datetime, datetime, Employee, bool]] = [(s, e_, person, False)]
                if rng.random() < 0.07:  # override: someone covers 1-2 days mid-shift
                    o_s = s + timedelta(days=rng.randint(1, 4))
                    o_e = o_s + timedelta(days=rng.randint(1, 2))
                    cover = rng.choice([x for x in elig if x is not prim and x is not sec])
                    pieces = [(s, o_s, person, False), (o_s, o_e, cover, True), (o_e, e_, person, False)]
                for ps, pe, who, ovr in pieces:
                    shift_id += 1
                    rows.append([shift_id, team, who.employee_id, rot, ps, pe, ovr,
                                 _pages(incs_by_team[team], rot, ps, pe)])
    w.shifts = rows


def _pages(incs: list[Incident], rot: str, s: datetime, e: datetime) -> int:
    eff_end = min(e, SNAPSHOT)
    if eff_end <= s:
        return 0
    frac = (eff_end - s).total_seconds() / (7 * 86400)
    n = 0
    for inc in incs:
        if not (s <= inc.detected_at < eff_end):
            continue
        if rot == "primary" and inc.severity in ("sev1", "sev2", "sev3"):
            n += 1
        elif rot == "secondary" and (inc.severity == "sev1" or inc.acknowledged_at is None
                                     or inc.acknowledged_at - inc.detected_at > timedelta(minutes=15)):
            n += 1  # escalations reach the secondary
    noise = 1.5 if rot == "primary" else 0.3  # non-incident pages (flapping alerts) per week
    return n + poisson(noise * frac)


# --------------------------------------------------------------------------------------
# Vendor contracts, costs and budgets
# --------------------------------------------------------------------------------------
# Vendor names match the names the doc corpus uses (T-011, review finding N7): Nimbusfield Cloud,
# Glintmetrics, Brightquill Messaging (MFA SMS) and Corvane Acquiring. Vendors with no doc mention keep
# their T-002 names. Renaming consumes no RNG; contract IDs and amounts are unchanged.
# (vendor, category, owner_team, annual USD, billing, cost_category, service_id, usage_based, first_start, term_months)
VENDORS: list[tuple[str, str, str, float, str, str, str | None, bool, date, int]] = [
    ("Nimbusfield Cloud", "cloud", "tm_sre", 1_750_000, "monthly", "", None, True, date(2023, 7, 1), 24),
    ("Driftwood CDN", "cloud", "tm_eng_platform", 96_000, "monthly", "network", "svc_api_gateway", True, date(2024, 3, 1), 12),
    ("Glintmetrics", "observability", "tm_sre", 210_000, "monthly", "observability", None, False, date(2023, 10, 1), 24),
    ("Pagerpost Alerting", "observability", "tm_sre", 38_000, "annual", "observability", None, False, date(2024, 2, 1), 12),
    ("Helpdeskly", "saas", "tm_sup_payments", 84_000, "annual", "saas_license", None, False, date(2023, 5, 1), 12),
    ("Cobblecode Repos", "saas", "tm_eng_platform", 61_000, "annual", "saas_license", None, False, date(2024, 1, 1), 12),
    ("Abacora ERP", "saas", "tm_finance", 72_000, "quarterly", "saas_license", None, False, date(2022, 7, 1), 36),
    ("Peoplewise HRIS", "saas", "tm_people", 45_000, "annual", "saas_license", None, False, date(2024, 9, 1), 12),
    ("Keystone Directory", "saas", "tm_security", 39_000, "annual", "saas_license", None, False, date(2024, 4, 1), 12),
    ("Slateboard Docs", "saas", "tm_people", 28_000, "monthly", "saas_license", None, False, date(2024, 6, 1), 12),
    ("Vaultline Secrets", "saas", "tm_security", 33_000, "annual", "saas_license", None, False, date(2023, 11, 1), 24),
    ("Chatterbox Team Chat", "saas", "tm_people", 52_000, "annual", "saas_license", None, False, date(2024, 8, 1), 12),
    ("Askmere Surveys", "saas", "tm_sup_enterprise", 14_000, "monthly", "saas_license", None, False, date(2024, 5, 1), 24),
    ("Ottermail Delivery", "communications", "tm_eng_platform", 66_000, "monthly", "communications", "svc_notification", True, date(2024, 1, 1), 12),
    ("Brightquill Messaging", "communications", "tm_eng_identity", 41_000, "monthly", "communications", "svc_mfa_sender", True, date(2025, 4, 1), 12),
    ("Corvane Acquiring", "payments_processing", "tm_eng_payments", 640_000, "monthly", "payments_processing", "svc_payments_api", True, date(2022, 1, 1), 36),
    ("Harbor Bank Payout Rails", "payments_processing", "tm_eng_payments", 180_000, "monthly", "payments_processing", "svc_payout_scheduler", True, date(2023, 4, 1), 24),
    ("Ashgrove Audit Partners", "professional_services", "tm_security", 120_000, "quarterly", "professional_services", None, False, date(2024, 10, 1), 12),
    ("Meridian Tax Advisory", "professional_services", "tm_finance", 54_000, "quarterly", "professional_services", None, False, date(2024, 1, 1), 24),
    ("Northgate Pen Testing", "professional_services", "tm_security", 48_000, "annual", "professional_services", None, False, date(2025, 2, 1), 12),
    ("Bellwether Recruiting", "professional_services", "tm_people", 90_000, "quarterly", "professional_services", None, False, date(2024, 7, 1), 12),
]
TERMINATIONS = {"Askmere Surveys": date(2025, 8, 31), "Bellwether Recruiting": date(2026, 2, 28)}
NOT_RENEWED = {"Northgate Pen Testing"}  # single term, expired, not renewed


def add_months(d: date, m: int) -> date:
    y, mo = divmod(d.month - 1 + m, 12)
    return date(d.year + y, mo + 1, 1)


def gen_contracts(w: World) -> None:
    n = 0
    for vname, cat, owner, annual, bill, ccat, svc, usage, first, term in VENDORS:
        prev: Contract | None = None
        start = first
        while True:
            n += 1
            end = add_months(start, term) - timedelta(days=1)
            value = annual if prev is None else round(prev.annual_value * rng.uniform(1.03, 1.12), -2)
            term_on = TERMINATIONS.get(vname) if TERMINATIONS.get(vname, date.max) <= end and TERMINATIONS.get(vname, date.min) >= start else None
            status = "terminated" if term_on else ("expired" if end < LAST_DAY else "active")
            notice = None if rng.random() < 0.15 else rng.choice([30, 60, 90])
            c = Contract(f"VC-{n:04d}", vname, cat, owner, start, end, float(value), bill,
                         rng.random() < 0.6, status, term_on, notice, prev.contract_id if prev else None,
                         ccat, svc, usage)
            w.contracts.append(c)
            prev = c
            if term_on or vname in NOT_RENEWED or end >= LAST_DAY:
                break
            start = end + timedelta(days=1)
    # Contract IDs follow vendor order then term order; renewal_of always points to a lower ID.


def contract_on(w: World, vendor: str, d: date) -> Contract | None:
    for c in w.contracts:
        if c.vendor_name == vendor and c.start_date <= d <= c.end_date and (c.terminated_on is None or d <= c.terminated_on):
            return c
    return None


# Daily cloud cost per service at Jan 2025 (USD) and category split. Sum ~5.35k/day (~$160k/month).
CLOUD_PROFILE: dict[str, tuple[float, dict[str, float]]] = {
    "svc_payments_api": (520, {"compute": 0.7, "network": 0.3}),
    "svc_ledger": (380, {"compute": 0.35, "database": 0.65}),
    "svc_invoice_worker": (110, {"compute": 1.0}),
    "svc_fraud_scorer": (260, {"compute": 0.85, "storage": 0.15}),
    "svc_payout_scheduler": (70, {"compute": 1.0}),
    "svc_auth": (300, {"compute": 0.8, "database": 0.2}),
    "svc_sso_gateway": (150, {"compute": 1.0}),
    "svc_user_profile": (140, {"compute": 0.5, "database": 0.5}),
    "svc_mfa_sender": (60, {"compute": 1.0}),
    "svc_order": (420, {"compute": 0.6, "database": 0.4}),
    "svc_inventory_sync": (130, {"compute": 0.7, "storage": 0.3}),
    "svc_shipping_tracker": (120, {"compute": 1.0}),
    "svc_returns": (40, {"compute": 1.0}),
    "svc_api_gateway": (480, {"compute": 0.55, "network": 0.45}),
    "svc_notification": (160, {"compute": 0.8, "network": 0.2}),
    "svc_search_indexer": (340, {"compute": 0.6, "storage": 0.4}),
    "svc_reporting_etl": (230, {"compute": 0.4, "storage": 0.6}),
    "svc_kafka": (560, {"compute": 0.5, "storage": 0.3, "network": 0.2}),
    "svc_postgres_primary": (900, {"database": 0.8, "storage": 0.2}),
    "svc_observability": (380, {"compute": 0.3, "storage": 0.7}),
}
SHARED_NETWORK_DAILY = 150.0  # NAT/egress not attributable to a service: service_id NULL, team tm_sre


def cloud_multiplier(sid: str, cat: str, d: date) -> float:
    m = months_since_start(d)
    if cat == "storage":
        f = 1.025 ** m  # storage only grows
    else:
        f = 1.016 ** m
        if cat == "compute" and d.weekday() >= 5:
            f *= 0.82  # autoscaling down at weekends
    if sid == "svc_search_indexer" and cat == "compute" and date(2026, 3, 9) <= d <= date(2026, 3, 29):
        f *= 3.4  # runaway reindex (see planted incident on 2026-03-10)
    if sid == "svc_reporting_etl" and cat == "storage" and d >= date(2025, 9, 1):
        f *= 1.45  # longer data retention policy from Sep 2025
    if sid == "svc_postgres_primary" and cat == "database" and d >= date(2026, 6, 1):
        f *= 1.22  # instance class upgrade June 2026
    if in_ranges(d, BF_WEEKS) and ((sid == "svc_payments_api" and cat == "network") or (sid == "svc_order" and cat == "compute")):
        f *= 1.7  # Black Friday traffic
    return f


def gen_costs(w: World) -> None:
    rows: list[tuple[Any, ...]] = []
    for i in range(N_DAYS):
        d = day(i)
        nimbus = contract_on(w, "Nimbusfield Cloud", d)
        assert nimbus is not None
        for s in SERVICES:
            sid = s["service_id"]
            if d < s["launched_on"]:
                continue
            base, split = CLOUD_PROFILE[sid]
            for cat, share in split.items():
                sigma = 0.02 if cat == "storage" else 0.06
                amt = base * share * cloud_multiplier(sid, cat, d) * lognormal(1.0, sigma)
                rows.append((d, s["owner_team"], sid, nimbus.contract_id, cat, round(amt, 2), d >= ESTIMATE_FROM))
        amt = SHARED_NETWORK_DAILY * 1.016 ** months_since_start(d) * lognormal(1.0, 0.1)
        rows.append((d, "tm_sre", None, nimbus.contract_id, "network", round(amt, 2), d >= ESTIMATE_FROM))
    # Vendor invoices dated the 1st of the billing month (annual: contract start month).
    for c in w.contracts:
        if c.vendor_name == "Nimbusfield Cloud":
            continue
        step = {"monthly": 1, "quarterly": 3, "annual": 12}[c.billing_frequency]
        k = 0
        while True:
            d = add_months(c.start_date, k)
            k += step
            if d > c.end_date or d > LAST_DAY or (c.terminated_on and d > c.terminated_on):
                break
            if d < FIRST_DAY:
                continue
            amt = c.annual_value * step / 12
            if c.usage_based:  # volume-driven vendors vary month to month and peak in November
                amt *= rng.uniform(0.85, 1.15) * (1.35 if d.month == 11 else 1.0)
            else:
                amt *= rng.choice([1.0, 1.0, 1.0, rng.uniform(1.0, 1.08)])  # occasional seat true-up
            # An invoice dated before the attributed service launched (Brightquill Messaging, 2025-04-01,
            # vs mfa-sender launch 2025-04-14) is a setup invoice: kept, but not attributed to the
            # service, so no service has a cost row before launched_on (T-002 review r1, B2).
            svc = c.service_id if c.service_id is None or d >= SERVICE_BY_ID[c.service_id]["launched_on"] else None
            rows.append((d, c.owner_team, svc, c.contract_id, c.cost_category, round(amt, 2), False))
    # Credits (negative): Nimbus committed-use credit after each quarter, plus one SLA credit.
    for q_end in [date(2025, 3, 31), date(2025, 6, 30), date(2025, 9, 30), date(2025, 12, 31),
                  date(2026, 3, 31), date(2026, 6, 30), date(2026, 9, 30)]:
        q_start = add_months(date(q_end.year, q_end.month, 1), -2)
        spend = sum(r[5] for r in rows if r[3] is not None and r[2] != "svc_api_gateway" and q_start <= r[0] <= q_end
                    and r[4] in ("compute", "storage", "database", "network"))
        cd = q_end + timedelta(days=1)
        rows.append((cd, "tm_sre", None, contract_on(w, "Nimbusfield Cloud", cd).contract_id, "credit",  # type: ignore[union-attr]
                     -round(spend * 0.015, 2), False))
    bw = contract_on(w, "Glintmetrics", date(2025, 7, 15))
    assert bw is not None
    rows.append((date(2025, 7, 15), "tm_sre", None, bw.contract_id, "credit", -4200.0, False))
    rows.sort(key=lambda r: (r[0], r[1], r[2] or "", r[4], r[3] or ""))
    w.costs = [[n, *r] for n, r in enumerate(rows, 1)]


COST_TO_BUDGET = {"compute": "cloud_infrastructure", "storage": "cloud_infrastructure", "database": "cloud_infrastructure",
                  "network": "cloud_infrastructure", "credit": "cloud_infrastructure", "observability": "saas_licenses",
                  "saas_license": "saas_licenses", "communications": "vendor_services",
                  "payments_processing": "vendor_services", "professional_services": "vendor_services"}


def gen_budgets(w: World) -> None:
    actual: dict[tuple[str, int, int, str], float] = {}
    for _, d, team, _sid, _cid, cat, amt, _est in w.costs:
        key = (team, d.year, (d.month - 1) // 3 + 1, COST_TO_BUDGET[cat])
        actual[key] = actual.get(key, 0.0) + amt
    quarters = [(y, q) for y in (2025, 2026) for q in (1, 2, 3, 4)] + [(2027, 1)]
    bid = 0
    for t in TEAMS:
        team = t["team_id"]
        kind = t["kind"]
        cats = ["saas_licenses"]
        if kind == "engineering":
            cats = ["cloud_infrastructure", "saas_licenses", "vendor_services", "contractors"]
        elif kind == "support":
            cats = ["saas_licenses", "contractors", "travel"]
        else:
            cats = ["saas_licenses", "vendor_services", "travel"]
        for y, q in quarters:
            for cat in cats:
                # Budgets are set from the trailing actuals (or a flat plan) with +-7% planning error,
                # so roughly a third of team-quarters overrun. 2026 Q4 is budgeted for the full quarter
                # although actuals stop at 2026-11-30; 2027 Q1 exists only as a draft.
                ref = actual.get((team, y, q, cat)) or actual.get((team, y - 1 if q == 1 else y, 4 if q == 1 else q - 1, cat))
                if ref is None or ref <= 0:
                    if cat in ("saas_licenses", "vendor_services") and not any(k[0] == team and k[3] == cat for k in actual):
                        continue  # the team has no spend of this kind at all: no budget line
                    ref = {"contractors": rng.uniform(30000, 90000), "travel": rng.uniform(5000, 25000)}.get(cat, rng.uniform(4000, 15000))
                if y == 2026 and q == 4 and (team, y, q, cat) in actual:
                    ref = ref * 1.5  # actuals cover 2 of 3 months
                amt = round(ref * rng.gauss(1.03, 0.07), -2)
                if (y, q) == (2027, 1):
                    status, appr = "draft", None
                else:
                    q_start = date(y, 3 * (q - 1) + 1, 1)
                    revised = rng.random() < 0.15
                    status = "revised" if revised else "approved"
                    appr = q_start + timedelta(days=rng.randint(10, 45)) if revised else q_start - timedelta(days=rng.randint(14, 28))
                bid += 1
                w.budgets.append([bid, team, y, q, cat, max(amt, 100.0), status, appr])


# --------------------------------------------------------------------------------------
# Corpus-linked rows (T-011)
# --------------------------------------------------------------------------------------
# 50 tickets and 19 incidents are cited by docs in data/docs/corpus. The docs are the richer
# narrative, so after generation the DB copies their facts from data/sql/pinned_links.yaml
# (written by extract_pinned_links.py). This consumes no RNG and changes no id, team, customer,
# created_at/started_at, severity, service or status, so every other row is byte-identical.
# On-call pages_received was computed from the generated times; the overlay asserts that each
# pinned incident stays in the same weekly shift and the same "acked within 15 minutes" bucket,
# so pages_received stays consistent.
ONCALL_EPOCH = datetime(2024, 12, 30, 9, 0, tzinfo=UTC)  # Monday handoff, same as gen_oncall


def _pin_minute(stamp: str, current: datetime | None, lower: datetime, what: str) -> datetime:
    """Turn a doc time (minute precision, UTC) into a timestamp.

    * If the generated value already falls in that minute, keep it (keeps the seconds; no diff).
    * Else use HH:MM:00. If that is earlier than the CHECK lower bound only because the bound
      has seconds in the same minute, use the bound. A doc minute earlier than that is a real
      contradiction and fails the build.
    """
    t = datetime.strptime(str(stamp), "%Y-%m-%d %H:%M").replace(tzinfo=UTC)
    if current is not None and current.replace(second=0, microsecond=0) == t:
        return current
    if t < lower:
        if lower - t >= timedelta(minutes=1):
            raise SystemExit(f"pinned_links: {what} {stamp} is before its lower bound {lower}")
        return lower
    return t


def apply_pinned_links(w: World, path: Path = PINNED_YAML) -> dict[str, int]:
    if not path.exists():
        raise SystemExit(f"{path} missing; run: python3 {Path(__file__).resolve().parent / 'extract_pinned_links.py'}")
    pins = yaml.safe_load(path.read_text(encoding="utf-8"))
    changed: dict[str, int] = {}

    def note(field_: str, old: Any, new: Any) -> None:
        if old != new:
            changed[field_] = changed.get(field_, 0) + 1

    by_tid = {r[0]: r for r in w.tickets}
    svc_by_name = {str(s["name"]): str(s["service_id"]) for s in SERVICES}
    inc_by_id = {i.incident_id: i for i in w.incidents}
    for tid, p in pins["tickets"].items():
        r = by_tid.get(tid)
        if r is None:
            raise SystemExit(f"pinned_links: ticket {tid} not generated")
        created: datetime = r[12]
        people = [e for e in w.employees if e.full_name == p["assignee_name"]]
        if len(people) != 1:
            raise SystemExit(f"pinned_links: {tid} assignee {p['assignee_name']!r} matches {len(people)} employees")
        e = people[0]
        if p.get("assignee_employee_id") not in (None, e.employee_id):
            raise SystemExit(f"pinned_links: {tid} assignee id {p['assignee_employee_id']} != {e.employee_id}")
        if e.team_id != r[1] or not e.active_on(created.date()):
            raise SystemExit(f"pinned_links: {tid} assignee {e.employee_id} not an active member of {r[1]}")
        note("tickets.subject", r[4], p["subject"])
        r[4] = p["subject"]
        note("tickets.assignee_id", r[11], e.employee_id)
        r[11] = e.employee_id
        first = _pin_minute(p["first_response_at"], r[13], created, f"{tid} first_response_at")
        last = max(first, datetime.strptime(str(p["last_note_at"]), "%Y-%m-%d %H:%M").replace(tzinfo=UTC))
        if last > SNAPSHOT:
            raise SystemExit(f"pinned_links: {tid} has a note after the snapshot")
        note("tickets.first_response_at", r[13], first)
        r[13] = first
        if r[14] is not None and last > r[14]:  # no agent note after the ticket was resolved
            note("tickets.resolved_at", r[14], last)
            r[14] = last
        if r[7] == "closed" and r[14] > SNAPSHOT - timedelta(days=4):
            raise SystemExit(f"pinned_links: {tid} would no longer be 'closed' under the status rule")
        # T-011 r2: primary service and the incident the doc names (data-T-011-r1 N1).
        svc = svc_by_name.get(str(p["service_name"]))
        if svc is None:
            raise SystemExit(f"pinned_links: {tid} service {p['service_name']!r} is not a service name")
        if r[9] not in (None, svc):
            raise SystemExit(f"pinned_links: {tid} doc service {svc} contradicts generated {r[9]}")
        note("tickets.service_id", r[9], svc)
        r[9] = svc
        if p.get("incident_id"):
            linked = inc_by_id.get(p["incident_id"])
            if linked is None or linked.started_at > created:
                raise SystemExit(f"pinned_links: {tid} incident {p['incident_id']} missing or starts after the ticket")
            if r[10] not in (None, linked.incident_id):
                raise SystemExit(f"pinned_links: {tid} doc incident {linked.incident_id} contradicts generated {r[10]}")
            note("tickets.incident_id", r[10], linked.incident_id)
            r[10] = linked.incident_id

    by_iid = {i.incident_id: i for i in w.incidents}
    dep_by_id = {d.deployment_id: d for d in w.deployments}

    def oncall_key(i: Incident) -> tuple[int, bool]:
        late = i.acknowledged_at is None or i.acknowledged_at - i.detected_at > timedelta(minutes=15)
        return (int((i.detected_at - ONCALL_EPOCH) // timedelta(days=7)), late)

    for iid, p in pins["incidents"].items():
        inc = by_iid.get(iid)
        if inc is None or inc.postmortem_ref != p["postmortem_ref"]:
            raise SystemExit(f"pinned_links: {iid} missing or postmortem_ref != {p['postmortem_ref']}")
        before = oncall_key(inc)
        note("incidents.title", inc.title, p["title"])
        inc.title = p["title"]
        note("incidents.root_cause_category", inc.root_cause, p["root_cause_category"])
        inc.root_cause = p["root_cause_category"]
        dep = None
        if p["caused_by_deployment_id"]:
            dep = dep_by_id.get(p["caused_by_deployment_id"])
            if dep is None or dep.service_id != inc.service_id or dep.environment != "production" \
                    or dep.started_at >= inc.started_at:
                raise SystemExit(f"pinned_links: {iid} caused_by {p['caused_by_deployment_id']} is not an earlier "
                                 f"production deploy of {inc.service_id}")
        note("incidents.caused_by_deployment_id", inc.caused_by.deployment_id if inc.caused_by else None,
             dep.deployment_id if dep else None)
        inc.caused_by = dep
        old_det = inc.detected_at
        if p["detected_at"]["value"]:
            inc.detected_at = _pin_minute(p["detected_at"]["value"], inc.detected_at, inc.started_at, f"{iid} detected_at")
        note("incidents.detected_at", old_det, inc.detected_at)
        old_ack = inc.acknowledged_at
        if p["acknowledged_at"]["value"]:
            inc.acknowledged_at = _pin_minute(p["acknowledged_at"]["value"], inc.acknowledged_at, inc.detected_at,
                                              f"{iid} acknowledged_at")
        elif inc.acknowledged_at is not None:  # not stated: keep the generated ack latency
            inc.acknowledged_at = inc.acknowledged_at + (inc.detected_at - old_det)
        note("incidents.acknowledged_at", old_ack, inc.acknowledged_at)
        old_res = inc.resolved_at
        if p["resolved_at"].get("relative_to") == "started_at":  # doc states the impact duration
            inc.resolved_at = inc.started_at + timedelta(minutes=int(p["resolved_at"]["offset_minutes"]))
        elif p["resolved_at"]["value"]:
            inc.resolved_at = _pin_minute(p["resolved_at"]["value"], inc.resolved_at,
                                          inc.acknowledged_at or inc.detected_at, f"{iid} resolved_at")
        note("incidents.resolved_at", old_res, inc.resolved_at)
        ok = (inc.status == "resolved" and inc.resolved_at is not None and inc.started_at <= inc.detected_at
              and (inc.acknowledged_at is None or inc.detected_at <= inc.acknowledged_at <= inc.resolved_at)
              and inc.detected_at <= inc.resolved_at <= SNAPSHOT)
        if not ok:
            raise SystemExit(f"pinned_links: {iid} times out of order after pinning")
        if oncall_key(inc) != before:
            raise SystemExit(f"pinned_links: {iid} moved to another on-call week or ack bucket; pages_received would drift")
    return changed


# --------------------------------------------------------------------------------------
# Output
# --------------------------------------------------------------------------------------
def copy_block(table: str, cols: list[str], rows: Iterable[Sequence[Any]]) -> str:
    out = [f"COPY {table} ({', '.join(cols)}) FROM stdin;"]
    out.extend("\t".join(fmt(v) for v in r) for r in rows)
    out.append("\\.\n")
    return "\n".join(out)


def build() -> tuple[str, dict[str, int], dict[str, int]]:
    w = World()
    gen_employees(w)
    gen_customers(w)
    gen_deployments(w)
    gen_incidents(w)
    gen_tickets(w)
    gen_oncall(w)
    gen_contracts(w)
    gen_costs(w)
    gen_budgets(w)
    pinned = apply_pinned_links(w)  # T-011: after every generator, consumes no RNG

    emp_rows = [[e.employee_id, e.full_name, e.work_email, e.team_id, e.title, e.level, e.manager_id,
                 e.employment_type, e.location, e.hire_date, e.termination_date, e.salary, e.bonus_target,
                 e.bank_last4] for e in w.employees]
    emp_rows.sort(key=lambda r: (r[6] is not None, r[0]))  # heads first (self-FK)
    cust_rows = [[c.customer_id, c.team_id, c.company_name, c.plan, c.region, c.country, c.mrr, c.signup,
                  c.churned, c.contact_name, c.contact_email, c.contact_phone, c.billing_address] for c in w.customers]
    dep_rows = [[d.deployment_id, d.service_id, d.environment, d.version, d.change_type, d.status, d.deployed_by,
                 d.started_at, d.finished_at, d.commit_sha, d.lead_time_hours] for d in w.deployments]
    inc_rows = [[i.incident_id, i.service_id, i.severity, i.title, i.status, i.started_at, i.detected_at,
                 i.acknowledged_at, i.resolved_at, i.root_cause, i.caused_by.deployment_id if i.caused_by else None,
                 i.commander_id, i.customer_impact, i.postmortem_required, i.postmortem_ref] for i in w.incidents]
    vc_rows = [[c.contract_id, c.vendor_name, c.category, c.owner_team, c.start_date, c.end_date, c.annual_value,
                c.billing_frequency, c.auto_renew, c.status, c.terminated_on, c.notice_period_days, c.renewal_of]
               for c in w.contracts]

    tables: list[tuple[str, list[str], list[list[Any]]]] = [
        ("teams", ["team_id", "name", "kind", "partner_eng_team", "cost_center", "slack_channel", "created_at"], team_rows()),
        ("services", ["service_id", "name", "owner_team", "tier", "language", "runtime", "slo_availability", "repo_url", "launched_on", "description"], service_rows()),
        ("employees", ["employee_id", "full_name", "work_email", "team_id", "title", "level", "manager_id", "employment_type", "location", "hire_date", "termination_date", "salary", "bonus_target", "bank_account_last4"], emp_rows),
        ("customers", ["customer_id", "team_id", "company_name", "plan", "region", "country", "mrr_usd", "signup_date", "churned_at", "contact_name", "contact_email", "contact_phone", "billing_address"], cust_rows),
        ("deployments", ["deployment_id", "service_id", "environment", "version", "change_type", "status", "deployed_by", "started_at", "finished_at", "commit_sha", "lead_time_hours"], dep_rows),
        ("incidents", ["incident_id", "service_id", "severity", "title", "status", "started_at", "detected_at", "acknowledged_at", "resolved_at", "root_cause_category", "caused_by_deployment_id", "commander_id", "customer_impact", "postmortem_required", "postmortem_ref"], inc_rows),
        ("tickets", ["ticket_id", "team_id", "customer_id", "requester_email", "subject", "category", "priority", "status", "channel", "service_id", "incident_id", "assignee_id", "created_at", "first_response_at", "resolved_at", "csat_score", "reopened_count"], w.tickets),
        ("oncall_shifts", ["shift_id", "team_id", "employee_id", "rotation", "starts_at", "ends_at", "is_override", "pages_received"], w.shifts),
        ("vendor_contracts", ["contract_id", "vendor_name", "category", "owner_team", "start_date", "end_date", "annual_value_usd", "billing_frequency", "auto_renew", "status", "terminated_on", "notice_period_days", "renewal_of"], vc_rows),
        ("cost_records", ["cost_id", "usage_date", "team_id", "service_id", "contract_id", "category", "amount_usd", "is_estimate"], w.costs),
        ("budgets", ["budget_id", "team_id", "fiscal_year", "fiscal_quarter", "category", "amount_usd", "status", "approved_on"], w.budgets),
    ]
    header = (
        "-- GENERATED by data/sql/seed.py (seed %d). Do not edit by hand.\n"
        "-- Data window 2025-01-01 .. 2026-11-30 UTC. Regenerate: python3 data/sql/seed.py\n"
        "SET client_encoding = 'UTF8';\nSET timezone = 'UTC';\nBEGIN;\n\n" % SEED
    )
    body = "\n".join(copy_block(t, c, r) for t, c, r in tables)
    counts = {t: len(r) for t, _, r in tables}
    return header + body + "\nCOMMIT;\n", counts, pinned


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--out", type=Path, default=DEFAULT_OUT)
    args = ap.parse_args()
    sql, counts, pinned = build()
    args.out.write_text(sql, encoding="utf-8", newline="\n")
    for t, n in counts.items():
        print(f"{t:18s} {n:6d}")
    print(f"{'TOTAL':18s} {sum(counts.values()):6d}")
    print("pinned (T-011): " + ", ".join(f"{k} {v}" for k, v in sorted(pinned.items())))


if __name__ == "__main__":
    main()
