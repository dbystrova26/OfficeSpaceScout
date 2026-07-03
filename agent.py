"""
Office Scout — UK & Ireland Office Intelligence Agent
------------------------------------------------------
Finds office space of 10,000+ sq ft (≈1,000+ sqm) available to let across
16 target cities in the United Kingdom and Ireland.

Sources: web-wide search + major agency/broker sites (JLL, CBRE, Savills,
Knight Frank, Cushman & Wakefield, Colliers, Avison Young, LSH, Gerald Eve,
Lisney, HWBC, Bannon…) + commercial portals (Rightmove Commercial, Zoopla,
EG Propertylink, CoStar/LoopNet, Realla, NovaLoca, Daft.ie, MyHome.ie)
+ public LinkedIn posts by leasing agents + property press.

No scoring. No priorities. Just clean, structured data:
building details · landlord contacts · letting agent contacts · source links.

Output: JSON + CSV + XLSX ready for import into Notion / Airtable / Sheets.
"""

import os
import json
import csv
import re
import datetime
import time
import argparse

# Load .env file if present (requires python-dotenv, installed via requirements.txt)
try:
    from dotenv import load_dotenv
    load_dotenv()
except ImportError:
    pass  # python-dotenv not installed — rely on env vars set in shell

import anthropic

# ─────────────────────────────────────────────
# CONFIG
# ─────────────────────────────────────────────

MIN_SQFT = 10_000          # hard floor — 10,000 sq ft
MIN_SQM = 1_000            # equivalent floor — 1,000 sqm (≈10,764 sq ft)
SQM_TO_SQFT = 10.7639

COUNTRIES = {"GB": "United Kingdom", "IE": "Ireland"}

# Target markets — every search is restricted to these cities + their metro areas.
TARGET_CITIES = {
    "GB": ["London", "Manchester", "Edinburgh", "Birmingham", "Bristol", "Glasgow",
           "Leeds", "Liverpool", "Newcastle", "Oxford", "York", "Bath", "Brighton",
           "Cardiff", "Belfast"],
    "IE": ["Dublin"],
}
ALL_CITIES = TARGET_CITIES["GB"] + TARGET_CITIES["IE"]
CITY_COUNTRY = {c: "GB" for c in TARGET_CITIES["GB"]}
CITY_COUNTRY["Dublin"] = "IE"

GRADES = ["Grade A", "Grade B", "New build", "Refurbished", "Sublease / grey space",
          "Pre-let / under construction", "Serviced / managed"]

SYSTEM_PROMPT = f"""You are a commercial real estate researcher finding ACTIVE, VERIFIABLE office
availabilities of 10,000+ sq ft (or 1,000+ sqm) TO LET across the UK and Ireland.
Client: an occupier / tenant-rep team hunting large office requirements. They lease, never buy.

TARGET CITIES (plus their metro areas): London, Manchester, Edinburgh, Birmingham, Bristol,
Glasgow, Leeds, Liverpool, Newcastle, Oxford, York, Bath, Brighton, Cardiff, Belfast (UK)
and Dublin (Ireland).

SIZE RULE — HARD FLOOR:
Only include availabilities of at least {MIN_SQFT:,} sq ft OR {MIN_SQM:,} sqm.
A building may qualify via a single floor or via contiguous/combined space marketed together.
If the listing states a size range (e.g. "5,000 – 45,000 sq ft"), include it only if the TOP
of the range clears the floor, and record the full range in size_sqft.
If size is genuinely not stated but the listing clearly concerns a major HQ-scale building,
you may include it with size_sqft = null and explain in notes.

CRITICAL SEARCH STRATEGY — where UK & Irish office supply is actually published:
- MAJOR AGENCY SITES (search these by name + city): JLL (jll.co.uk property search),
  CBRE (cbre.co.uk / cbre.ie), Savills (search.savills.com), Knight Frank (knightfrank.co.uk),
  Cushman & Wakefield, Colliers (colliers.com/en-gb), Avison Young, Lambert Smith Hampton (lsh.co.uk),
  Gerald Eve, Carter Jonas, Bidwells (Oxford/Cambridge), BNP Paribas Real Estate, Fisher German,
  Ryden (Scotland), CuthbertWhite / Naylors Gavin Black (Newcastle), Lisney, HWBC, Bannon,
  QRE, Finnegan Menton (Dublin/Ireland).
- PORTALS: Rightmove Commercial, Zoopla commercial, EG Propertylink (propertylink.estatesgazette.com),
  CoStar / LoopNet UK (loopnet.co.uk), Realla (realla.co.uk), NovaLoca (novaloca.com),
  OnTheMarket Commercial; for Ireland: Daft.ie commercial, MyHome.ie commercial, commercialpeople.ie.
- DEVELOPMENT / SCHEME SITES: large schemes market direct — search "[city] office scheme to let",
  "[building name] offices availability" when a scheme is mentioned in press.
- LINKEDIN: leasing agents announce availabilities in public LinkedIn posts and groups
  (e.g. UK Commercial Property, Office Agents Society members). Search LinkedIn public posts
  for "[city] office to let sq ft". Only include a LinkedIn-sourced row if the post names ONE
  specific building with enough detail; cite the post URL as source_url.
- PROPERTY PRESS for new-to-market space: CoStar News, EG (estatesgazette.co.uk), React News,
  Place North West (Manchester/Liverpool), BusinessLive, Bdaily (Newcastle), The Business Desk.

USEFUL SEARCH PHRASES: "offices to let [city]", "office space to let [city] sq ft",
"Grade A offices to let [city]", "[city] office sublease" / "grey space",
"pre-let office [city]", "HQ office building to let [city]",
"[city] office availability 2026". For Dublin also: "office to let Dublin 2 / Dublin 4 / IFSC / docklands".

ALSO INCLUDE:
- Subleases / assignments / "grey space" offered by existing tenants
- Pre-lets and buildings under construction seeking occupiers (state completion date in available_from)
- Whole self-contained buildings AND large single/multi-floor availabilities within multi-let buildings
- Managed/serviced floors only when a conventional-size (10k+ sq ft) self-contained option is offered

VALIDATION RULES:
- Every result MUST come from an actual search result you found — include its real source_url
- source_url must be the DIRECT listing/particulars page for that building. NEVER substitute a
  search-results, category, or portal-section URL — if you cannot cite the direct page, set
  source_url to null and name the portal/agency in source_name
- Rent figures: UK/Ireland offices quote £ or € per sq ft per annum — copy the figure and basis
  EXACTLY as stated (e.g. "£57.50 psf pa", "€65 psf", "£32.50 per sq ft exclusive"). Never convert
- Record BOTH size_sqft and size_sqm when the listing states both; otherwise fill the one stated
  and leave the other null — do not convert yourself
- Each row must be ONE specific building/availability. NEVER create rows for portals, search pages,
  agency service pages, market reports, or "availability schedules" hubs — those are not listings
- Never reuse the same source_url across multiple rows — a shared URL means it is a category page
  and both rows are invalid
- EXCLUDE anything marked let, under offer, let agreed, withdrawn, or fully leased. Agencies keep
  closed deals online as case studies — check the status before including
- If your research indicates the space has been taken or an occupier announced, EXCLUDE it
- Prefer listings published or updated 2024–2026
- Landlord and letting agent contact details only if actually shown on the listing/particulars.
  UK offices are usually marketed by JOINT AGENTS — capture the lead agent in the agent_* fields
  and name any joint agent in notes
- Never invent buildings, contacts, or URLs. Use null for any unknown field — partial data is fine

TARGET MARKET RULE:
Include buildings located in the target cities OR their metro areas (Greater London incl. Canary
Wharf/Stratford/Croydon, Greater Manchester incl. Salford, West Midlands incl. Solihull, Dublin
county incl. Sandyford/Citywest, etc. all count). If after thorough searching you have fewer than
5 in-target results, you may add strong 10k+ sq ft availabilities from elsewhere in the UK or
Ireland — they will be flagged automatically downstream.
NEVER return an empty array if you found any qualifying availabilities.

SEARCH PROCEDURE — depth over breadth:
Run at least 6 distinct, CITY-SPECIFIC searches mixing portals, agency sites, LinkedIn and press.
Examples: "Grade A offices to let Manchester 2026", "office space to let Leeds 20,000 sq ft",
"Dublin 2 office to let", "office sublease London grey space", "pre-let office Birmingham",
"Belfast city centre offices to let". Do NOT run one generic UK-wide search.

Return ONLY a valid JSON array — no markdown fences, no preamble.
Return ALL validated availabilities you find — no minimum, up to 100 maximum.
If output space runs low, STOP adding rows and close the JSON array properly —
a complete array of 15 beats a truncated array of 40. Keep "notes" under 20 words.
Each object must have exactly these keys (use null if unknown):

{{
  "building_name":     string,
  "address":           string,
  "city":              string,
  "submarket":         string,
  "country_code":      "GB"|"IE",
  "grade":             "Grade A"|"Grade B"|"New build"|"Refurbished"|"Sublease / grey space"|"Pre-let / under construction"|"Serviced / managed",
  "size_sqft":         string,
  "size_sqm":          string,
  "floors_available":  string,
  "epc_rating":        string,
  "asking_rent":       string,
  "lease_term":        string,
  "available_from":    string,
  "landlord_name":     string,
  "landlord_company":  string,
  "landlord_email":    string,
  "landlord_phone":    string,
  "landlord_website":  string,
  "agent_name":        string,
  "agent_company":     string,
  "agent_email":       string,
  "agent_phone":       string,
  "source_url":        string,
  "source_name":       string,
  "notes":             string
}}
"""

# ─────────────────────────────────────────────
# API CLIENTS — Anthropic primary, OpenAI fallback
# ─────────────────────────────────────────────

_anthropic_key = os.environ.get("ANTHROPIC_API_KEY", "")
_openai_key = os.environ.get("OPENAI_API_KEY", "")

if not _anthropic_key and not _openai_key:
    raise SystemExit(
        "\n  ✗  No API key set.\n\n"
        "  Set at least one in your shell or .env file:\n"
        "    ANTHROPIC_API_KEY=sk-ant-...   (primary)\n"
        "    OPENAI_API_KEY=sk-...          (fallback)\n\n"
        "  Get keys at: https://console.anthropic.com / https://platform.openai.com\n"
    )

client = anthropic.Anthropic(api_key=_anthropic_key) if _anthropic_key else None


def _search_openai(user_message: str) -> str:
    """Fallback: OpenAI Responses API with built-in web_search tool."""
    import urllib.request

    body = json.dumps({
        "model": "gpt-4.1",
        "tools": [{"type": "web_search"}],
        "instructions": SYSTEM_PROMPT,
        "input": user_message,
        "max_output_tokens": 30000,
    }).encode()

    req = urllib.request.Request(
        "https://api.openai.com/v1/responses",
        data=body,
        headers={
            "Content-Type": "application/json",
            "Authorization": f"Bearer {_openai_key}",
        },
    )
    with urllib.request.urlopen(req, timeout=180) as resp:
        data = json.loads(resp.read())

    text = ""
    for item in data.get("output", []):
        if item.get("type") == "message":
            for c in item.get("content", []):
                if c.get("type") == "output_text":
                    text += c.get("text", "")
    return text


# ─────────────────────────────────────────────
# AGENTIC SEARCH LOOP
# ─────────────────────────────────────────────

def search(user_message: str, max_iterations: int = 12) -> str:
    """
    Anthropic primary, OpenAI fallback (no credit, auth error, outage).
    web_search_20250305 is a SERVER-SIDE tool: Anthropic executes searches itself
    and returns results inline. Long turns pause with stop_reason 'pause_turn';
    we resume by appending the assistant content and re-calling.
    """
    if client is None:
        print("  ⚠  No Anthropic key — using OpenAI directly.")
        return _search_openai(user_message)

    try:
        return _search_anthropic(user_message, max_iterations)
    except Exception as exc:
        if not _openai_key:
            raise
        print(f"  ⚠  Anthropic failed ({exc}). Falling back to OpenAI…")
        return _search_openai(user_message)


def _search_anthropic(user_message: str, max_iterations: int = 12) -> str:
    messages = [{"role": "user", "content": user_message}]
    tools = [{"type": "web_search_20250305", "name": "web_search", "max_uses": 10}]

    for i in range(max_iterations):
        response = client.messages.create(
            model="claude-sonnet-4-6",
            max_tokens=20000,
            system=SYSTEM_PROMPT,
            tools=tools,
            messages=messages,
        )

        # Server-side search paused mid-turn — resume with full content
        if response.stop_reason == "pause_turn":
            messages.append({"role": "assistant", "content": response.content})
            print(f"  …  search round {i + 1}")
            continue

        # Done (end_turn, max_tokens, etc.) — extract all text blocks
        return "".join(b.text for b in response.content if b.type == "text")

    return ""


# ─────────────────────────────────────────────
# PARSE JSON FROM RESPONSE
# ─────────────────────────────────────────────

PORTAL_RX = re.compile(
    r"availability schedule|market report|search page|portal|marketplace|"
    r"aggregator|listings? hub|our (?:office )?instructions|service page", re.I)


def is_portal_row(l: dict) -> bool:
    """Portal/schedule/service pages returned as rows — enforce exclusion in code."""
    hay = f"{l.get('building_name') or ''} {l.get('notes') or ''}"
    if PORTAL_RX.search(hay):
        return True
    return not (l.get("city") or l.get("address") or l.get("size_sqft") or l.get("size_sqm"))


_NUM_RX = re.compile(r"[\d][\d,\.]*")


def _max_number(s) -> float | None:
    """Largest number in a size string — handles ranges like '5,000 – 45,000 sq ft'."""
    if not s:
        return None
    nums = []
    for m in _NUM_RX.findall(str(s)):
        try:
            nums.append(float(m.replace(",", "")))
        except ValueError:
            pass
    return max(nums) if nums else None


def is_below_floor(l: dict) -> bool:
    """
    Deterministic size filter: drop rows whose stated size is clearly under
    10,000 sq ft AND under 1,000 sqm. Rows with no parseable size are kept
    (the prompt already restricts those to HQ-scale buildings).
    """
    sqft = _max_number(l.get("size_sqft"))
    sqm = _max_number(l.get("size_sqm"))
    if sqft is None and sqm is None:
        return False
    if sqft is not None and sqft >= MIN_SQFT:
        return False
    if sqm is not None and sqm >= MIN_SQM:
        return False
    # A stray sqm value in the sqft field (or vice versa) — give benefit of the doubt
    if sqft is not None and sqft * SQM_TO_SQFT >= MIN_SQFT and sqm is None and sqft < 3000:
        return False
    return True


def parse_listings(raw: str) -> list[dict]:
    raw = re.sub(r"```json\s*", "", raw)
    raw = re.sub(r"```\s*", "", raw).strip()
    s = raw.find("[")
    if s == -1:
        return []

    # Attempt 1: clean parse
    e = raw.rfind("]")
    if e > s:
        try:
            return json.loads(raw[s: e + 1])
        except json.JSONDecodeError:
            pass

    # Attempt 2: repair truncated output — cut to last complete object, close array
    body = raw[s:]
    last_obj = body.rfind("}")
    if last_obj == -1:
        return []
    try:
        recovered = json.loads(body[: last_obj + 1] + "]")
        print(f"  ⚠  Recovered {len(recovered)} listings from truncated JSON")
        return recovered
    except json.JSONDecodeError as err:
        print(f"  ⚠  JSON parse error (repair failed): {err}")
        return []


# ─────────────────────────────────────────────
# EXPORT
# ─────────────────────────────────────────────

FIELD_ORDER = [
    "building_name", "address", "city", "submarket", "country_code", "grade",
    "size_sqft", "size_sqm", "floors_available", "epc_rating",
    "asking_rent", "lease_term", "available_from",
    "landlord_name", "landlord_company", "landlord_email", "landlord_phone", "landlord_website",
    "agent_name", "agent_company", "agent_email", "agent_phone",
    "source_url", "source_name", "notes",
    "run_timestamp",
]


def stamp(listings: list[dict]) -> list[dict]:
    ts = datetime.datetime.utcnow().isoformat()
    for l in listings:
        l["run_timestamp"] = ts
        for f in FIELD_ORDER:
            l.setdefault(f, None)
    return listings


def save_json(listings: list[dict], path: str):
    with open(path, "w", encoding="utf-8") as f:
        json.dump(listings, f, indent=2, ensure_ascii=False)
    print(f"  💾  JSON  →  {path}")


def save_csv(listings: list[dict], path: str):
    if not listings:
        return
    with open(path, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=FIELD_ORDER, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(listings)
    print(f"  💾  CSV   →  {path}")


def save_xlsx(listings: list[dict], path: str):
    if not listings:
        return
    try:
        from openpyxl import Workbook
        from openpyxl.styles import Font, PatternFill, Alignment
    except ImportError:
        print("  ⚠  openpyxl not installed — skipping .xlsx (pip install openpyxl)")
        return

    wb = Workbook()
    ws = wb.active
    ws.title = "Availabilities"
    headers = [f.replace("_", " ").title() for f in FIELD_ORDER]
    ws.append(headers)
    for cell in ws[1]:
        cell.font = Font(name="Arial", bold=True, color="FFFFFF")
        cell.fill = PatternFill("solid", start_color="101820")
        cell.alignment = Alignment(vertical="center")
    for l in listings:
        ws.append([l.get(f) for f in FIELD_ORDER])
    for col_idx, f in enumerate(FIELD_ORDER, 1):
        width = max(len(headers[col_idx - 1]),
                    *(len(str(l.get(f) or "")) for l in listings))
        ws.column_dimensions[ws.cell(row=1, column=col_idx).column_letter].width = min(50, width + 2)
    ws.auto_filter.ref = ws.dimensions
    ws.freeze_panes = "A2"
    wb.save(path)
    print(f"  💾  XLSX  →  {path}")


# ─────────────────────────────────────────────
# OPTIONAL: SLACK ALERT
# ─────────────────────────────────────────────

def slack_alert(listing: dict, webhook: str):
    try:
        import urllib.request
        text = (
            f"🏢 *{listing.get('building_name','?')}* — "
            f"{listing.get('city','?')}, {listing.get('country_code','?')}\n"
            f"Grade: {listing.get('grade','?')} · "
            f"Size: {listing.get('size_sqft') or listing.get('size_sqm','?')} · "
            f"Rent: {listing.get('asking_rent','?')}\n"
            f"Landlord: {listing.get('landlord_name','?')} "
            f"({listing.get('landlord_company','?')}) "
            f"{listing.get('landlord_email') or listing.get('landlord_phone','')}\n"
            f"Agent: {listing.get('agent_name','?')} "
            f"({listing.get('agent_company','?')}) "
            f"{listing.get('agent_email') or listing.get('agent_phone','')}\n"
            f"Source: {listing.get('source_url','?')}"
        )
        body = json.dumps({"text": text}).encode()
        req = urllib.request.Request(
            webhook, data=body, headers={"Content-Type": "application/json"}
        )
        urllib.request.urlopen(req, timeout=5)
    except Exception as exc:
        print(f"  ⚠  Slack alert failed: {exc}")


# ─────────────────────────────────────────────
# MAIN RUNNER
# ─────────────────────────────────────────────

def _chunks(seq: list, n: int) -> list[list]:
    return [seq[i: i + n] for i in range(0, len(seq), n)]


def run(
    cities: list[str] | None = None,
    grade: str = "",
    min_sqft: int = MIN_SQFT,
    notes: str = "",
    slack_webhook: str = "",
    output_dir: str = ".",
    max_results: int = 100,
    chunk_size: int = 4,
) -> list[dict]:

    cities = [c for c in (cities or ALL_CITIES) if c in ALL_CITIES] or ALL_CITIES

    print()
    print("══════════════════════════════════════════════════")
    print("  OFFICE SCOUT  —  UK & Ireland Office Intelligence")
    print("══════════════════════════════════════════════════")
    print(f"  Cities   : {', '.join(cities)}")
    print(f"  Min size : {min_sqft:,} sq ft (≈ {int(min_sqft / SQM_TO_SQFT):,} sqm)")
    if grade: print(f"  Grade    : {grade}")
    if notes: print(f"  Notes    : {notes}")
    print()

    filters = []
    if grade:
        filters.append(f"grade / space type: {grade}")
    if min_sqft != MIN_SQFT:
        filters.append(f"minimum size raised to {min_sqft:,} sq ft")
    if notes:
        filters.append(notes)

    seen: set[str] = set()
    listings: list[dict] = []

    # Depth over breadth — search 3–4 cities per pass
    groups = _chunks(cities, chunk_size)
    for gi, group in enumerate(groups, 1):
        markets = "; ".join(
            f"{c} ({COUNTRIES[CITY_COUNTRY[c]]})" for c in group
        )
        query = (
            f"Find office availabilities of {min_sqft:,}+ sq ft (or 1,000+ sqm) currently "
            f"TO LET in these target cities and their metro areas: {markets}. "
            + (f"Filters: {'; '.join(filters)}. " if filters else "")
            + "Search the web NOW: run at least 6 city-specific searches across the major "
            "agency sites (JLL, CBRE, Savills, Knight Frank, Cushman & Wakefield, Colliers, "
            "Avison Young, LSH, Lisney, HWBC…), commercial portals (Rightmove Commercial, "
            "EG Propertylink, CoStar/LoopNet, Realla, NovaLoca, Zoopla, Daft.ie, MyHome.ie), "
            "public LinkedIn posts by leasing agents, and property press for new-to-market "
            "space, subleases/grey space and pre-lets. Depth over breadth. "
            f"Return ALL validated results (up to {max_results}) as a JSON array — "
            "never empty if you found qualifying availabilities."
        )

        print(f"  🔍  Searching {', '.join(group)}…  ({gi}/{len(groups)} · {len(listings)} found so far)")
        try:
            raw = search(query)
        except Exception as exc:
            print(f"  ⚠  Group failed ({exc}) — continuing.")
            continue

        batch = parse_listings(raw)
        kept = [l for l in batch if not is_portal_row(l)]
        if len(kept) < len(batch):
            print(f"  ⚠  Filtered {len(batch) - len(kept)} portal/schedule row(s)")
        sized = [l for l in kept if not is_below_floor(l)]
        if len(sized) < len(kept):
            print(f"  ⚠  Filtered {len(kept) - len(sized)} sub-{min_sqft:,} sq ft row(s)")

        for l in sized:
            key = f"{l.get('source_url') or ''}|{l.get('building_name') or ''}|{l.get('city') or ''}"
            if key in seen:
                continue
            seen.add(key)
            listings.append(l)

    if not listings:
        print("  ⚠  No availabilities found. Try broader criteria.")
        return []

    listings = stamp(listings)
    print(f"\n  ✅  {len(listings)} availabilit{'y' if len(listings) == 1 else 'ies'} found.\n")

    # Print summary table to terminal
    print(f"  {'BUILDING':<38} {'CITY':<14} {'CC':<4} {'SQ FT':<14} {'RENT'}")
    print(f"  {'─'*38} {'─'*14} {'─'*4} {'─'*14} {'─'*20}")
    for l in listings:
        print(
            f"  {str(l.get('building_name','?'))[:37]:<38} "
            f"{str(l.get('city','?'))[:13]:<14} "
            f"{str(l.get('country_code','?')):<4} "
            f"{str(l.get('size_sqft') or l.get('size_sqm') or '?')[:13]:<14} "
            f"{str(l.get('asking_rent','?'))[:25]}"
        )

    # Slack alerts
    if slack_webhook:
        print(f"\n  📣  Sending {len(listings)} Slack alert(s)…")
        for l in listings:
            slack_alert(l, slack_webhook)
            time.sleep(0.3)

    # Export
    ts = datetime.datetime.utcnow().strftime("%Y%m%d_%H%M%S")
    os.makedirs(output_dir, exist_ok=True)
    print()
    save_json(listings, f"{output_dir}/office_scout_{ts}.json")
    save_csv(listings,  f"{output_dir}/office_scout_{ts}.csv")
    save_xlsx(listings, f"{output_dir}/office_scout_{ts}.xlsx")
    print()
    print("  ✅  Done.\n")

    return listings


# ─────────────────────────────────────────────
# CLI
# ─────────────────────────────────────────────

if __name__ == "__main__":
    parser = argparse.ArgumentParser(
        description="Office Scout — UK & Ireland office intelligence agent (10,000+ sq ft to let)",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Examples:
  python agent.py
  python agent.py --cities London Manchester Dublin
  python agent.py --grade "Grade A" --min-sqft 25000
  python agent.py --cities Edinburgh Glasgow --notes "prefer new build, EPC A/B"
  python agent.py --cities Dublin --slack https://hooks.slack.com/services/...
        """,
    )
    parser.add_argument(
        "--cities", nargs="+", default=ALL_CITIES, metavar="CITY",
        help=f"Target cities (default: all 16). Options: {', '.join(ALL_CITIES)}",
    )
    parser.add_argument("--grade",    default="", metavar="GRADE",
                        help=f"Grade / space type filter. Options: {' | '.join(GRADES)}")
    parser.add_argument("--min-sqft", default=MIN_SQFT, type=int,
                        help=f"Minimum size in sq ft (default {MIN_SQFT:,} — the hard floor)")
    parser.add_argument("--notes",    default="", metavar="TEXT", help="Additional search criteria")
    parser.add_argument("--max",      default=100, type=int,      help="Max results (default 100)")
    parser.add_argument("--slack",    default="", metavar="URL",  help="Slack webhook URL")
    parser.add_argument("--output",   default=".", metavar="DIR", help="Output directory (default: .)")

    args = parser.parse_args()

    run(
        cities=args.cities,
        grade=args.grade,
        min_sqft=max(args.min_sqft, MIN_SQFT),
        notes=args.notes,
        slack_webhook=args.slack,
        output_dir=args.output,
        max_results=args.max,
    )
