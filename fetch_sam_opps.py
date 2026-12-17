import argparse
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import hashlib
import html
import json
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

SAM_SEARCH_URL = "https://sam.gov/api/prod/sgs/v1/search/"
SAM_DETAIL_BASE = "https://sam.gov/api/prod/opps/v2/opportunities"
SAM_WEB_BASE = "https://sam.gov/opp"
USER_AGENT = "PastLight-SAMContractsCLI/1.0 (+https://pastlight.dev/)"
APIFY_ACTOR_URL = "https://apify.com/zhengheee/sam-gov-contracts-diff"
PASTLIGHT_URL = "https://pastlight.dev/"

VALID_NOTICE_TYPES = {"o", "k", "p", "r", "s", "a"}
NOTICE_TYPE_LABELS = {
    "o": "Solicitation",
    "k": "Combined Synopsis/Solicitation",
    "p": "Presolicitation",
    "r": "Sources Sought",
    "s": "Special Notice",
    "a": "Award Notice",
}
PRIORITY_RANK = {"HIGH": 3, "MEDIUM": 2, "LOW": 1}


def clean_text(val):
    if val is None:
        return ""
    return re.sub(r"\s+", " ", str(val)).strip()


def strip_html(val):
    if not val:
        return ""
    text = re.sub(r"<[^>]+>", " ", str(val))
    return clean_text(html.unescape(text))


def normalize_iso_date(raw):
    s = clean_text(raw)
    if not s:
        return None
    if re.match(r"^\d{4}-\d{2}-\d{2}", s):
        return s[:10]
    return None


def compute_days_until(iso_date, now_dt=None):
    if not iso_date or not re.match(r"^\d{4}-\d{2}-\d{2}$", iso_date):
        return None
    if now_dt is None:
        now_dt = datetime.now(timezone.utc)
    today = datetime(now_dt.year, now_dt.month, now_dt.day, tzinfo=timezone.utc)
    try:
        target = datetime.strptime(iso_date, "%Y-%m-%d").replace(tzinfo=timezone.utc)
    except ValueError:
        return None
    return int((target - today).days)


def parse_positive_usd(raw):
    if raw is None or raw == "":
        return None
    if isinstance(raw, (int, float)):
        return float(raw) if raw > 0 else None
    cleaned = re.sub(r"[$,\s]", "", str(raw)).strip()
    if not cleaned:
        return None
    try:
        num = float(cleaned)
    except ValueError:
        return None
    return num if num > 0 else None


def compute_snapshot_sha256(record):
    canonical = {
        "opportunity_id": record["opportunity_id"],
        "solicitation_number": record["solicitation_number"],
        "notice_type_code": record["notice_type_code"],
        "title": record["title"],
        "department": record["department"],
        "agency": record["agency"],
        "naics_codes": record["naics_codes"],
        "psc_code": record["psc_code"],
        "set_aside_code": record["set_aside_code"],
        "modified_date": record["modified_date"],
        "response_deadline": record["response_deadline"],
        "primary_contact_email": record["primary_contact_email"],
        "is_active": record["is_active"],
    }
    encoded = json.dumps(canonical, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def classify_opportunity(record, now_dt=None):
    if now_dt is None:
        now_dt = datetime.now(timezone.utc)
    flags = []
    if record["notice_type_code"] in ("o", "k"):
        flags.append("ACTIVE_RFP")
    if record["notice_type_code"] in ("p", "r"):
        flags.append("EARLY_PRESOLICITATION")
    if record["notice_type_code"] == "a":
        flags.append("AWARD_NOTICE")
    if record["is_small_business_set_aside"]:
        flags.append("SMALL_BUSINESS_SET_ASIDE")
    d = record["days_until_deadline"]
    if d is not None and 0 <= d <= 14:
        flags.append("URGENT_DEADLINE")
    if record["primary_contact_email"]:
        flags.append("DIRECT_CO_EMAIL")
    if record["modified_date"]:
        try:
            mod_str = record["modified_date"].replace("Z", "+00:00")
            mod_dt = datetime.fromisoformat(mod_str)
            if mod_dt.tzinfo is None:
                mod_dt = mod_dt.replace(tzinfo=timezone.utc)
            if (now_dt - mod_dt).total_seconds() <= 72 * 3600:
                flags.append("NEWLY_MODIFIED")
        except ValueError:
            pass

    priority = "LOW"
    if (
        ("ACTIVE_RFP" in flags and ("SMALL_BUSINESS_SET_ASIDE" in flags or "URGENT_DEADLINE" in flags))
        or ("ACTIVE_RFP" in flags and "DIRECT_CO_EMAIL" in flags and "NEWLY_MODIFIED" in flags)
    ):
        priority = "HIGH"
    elif "ACTIVE_RFP" in flags or "EARLY_PRESOLICITATION" in flags or "SMALL_BUSINESS_SET_ASIDE" in flags:
        priority = "MEDIUM"
    return priority, flags


def extract_org_levels(hierarchy):
    by_level = {}
    items = hierarchy if isinstance(hierarchy, list) else []
    for item in items:
        if isinstance(item, dict) and item.get("level") is not None and item.get("name"):
            by_level[int(item["level"])] = clean_text(item["name"])
    first_name = clean_text(items[0].get("name")) if items and isinstance(items[0], dict) else None
    return {
        "department": by_level.get(1) or first_name or None,
        "agency": by_level.get(2) or None,
        "office": by_level.get(3) or None,
    }


def extract_naics(d2):
    raw = d2.get("naics") if isinstance(d2, dict) else []
    codes = []
    seen = set()
    for entry in raw or []:
        if isinstance(entry, dict):
            val = entry.get("code")
            items = val if isinstance(val, list) else [val]
            for c in items:
                s = clean_text(c)
                if s and s not in seen:
                    seen.add(s)
                    codes.append(s)
        elif isinstance(entry, str):
            s = clean_text(entry)
            if s and s not in seen:
                seen.add(s)
                codes.append(s)
    return codes


def extract_contacts(d2):
    pocs = d2.get("pointOfContact") if isinstance(d2, dict) else []
    if not isinstance(pocs, list):
        pocs = []
    primary = None
    for p in pocs:
        if isinstance(p, dict) and clean_text(p.get("type")).lower() == "primary":
            primary = p
            break
    if primary is None and pocs and isinstance(pocs[0], dict):
        primary = pocs[0]
    secondary = None
    for p in pocs:
        if p is not primary and isinstance(p, dict) and clean_text(p.get("email")):
            secondary = p
            break
    if secondary is None and len(pocs) > 1 and isinstance(pocs[1], dict):
        secondary = pocs[1]
    return {
        "primary_contact_name": clean_text(primary.get("fullName")) if primary else None,
        "primary_contact_email": clean_text(primary.get("email")) if primary else None,
        "primary_contact_phone": clean_text(primary.get("phone")) if primary else None,
        "secondary_contact_email": clean_text(secondary.get("email")) if secondary else None,
    }


def normalize_opportunity(hit, detail_resp=None, now_dt=None):
    if not isinstance(hit, dict):
        return None
    opp_id = clean_text(hit.get("_id") or (detail_resp or {}).get("opportunityId") or (detail_resp or {}).get("id"))
    if not opp_id:
        return None

    d2 = (detail_resp or {}).get("data2") if isinstance(detail_resp, dict) else {}
    if not isinstance(d2, dict):
        d2 = {}

    hit_type = hit.get("type") if isinstance(hit.get("type"), dict) else {}
    type_code = clean_text(hit_type.get("code") or d2.get("type")).lower() or None
    type_label = clean_text(hit_type.get("value")) or (NOTICE_TYPE_LABELS.get(type_code, type_code) if type_code else None)

    orgs = extract_org_levels(hit.get("organizationHierarchy"))
    naics_codes = extract_naics(d2)
    psc_code = clean_text(d2.get("classificationCode")) or None

    sol = d2.get("solicitation") if isinstance(d2.get("solicitation"), dict) else {}
    raw_sa = clean_text(sol.get("setAside") or hit.get("setAside")).upper()
    set_aside_code = raw_sa if raw_sa and raw_sa != "NONE" else None

    publish_date = normalize_iso_date(hit.get("publishDate") or (detail_resp or {}).get("postedDate"))
    modified_raw = clean_text(hit.get("modifiedDate") or (detail_resp or {}).get("modifiedDate")) or None
    deadlines = sol.get("deadlines") if isinstance(sol.get("deadlines"), dict) else {}
    deadline_raw = deadlines.get("response") or hit.get("responseDate") or hit.get("responseDateActual")
    response_deadline = normalize_iso_date(deadline_raw)
    days_until = compute_days_until(response_deadline, now_dt)

    pop = d2.get("placeOfPerformance") if isinstance(d2.get("placeOfPerformance"), dict) else {}
    pop_city_val = pop.get("city")
    pop_state_val = pop.get("state")
    pop_country_val = pop.get("country")

    contacts = extract_contacts(d2)
    award_obj = d2.get("award") if isinstance(d2.get("award"), dict) and d2.get("award") else (hit.get("award") or {})
    if not isinstance(award_obj, dict):
        award_obj = {}
    awardee = award_obj.get("awardee") if isinstance(award_obj.get("awardee"), dict) else {}

    raw_body = ""
    desc = (detail_resp or {}).get("description") if isinstance(detail_resp, dict) else None
    if isinstance(desc, list) and desc and isinstance(desc[0], dict):
        raw_body = desc[0].get("body") or ""
    elif isinstance(desc, str):
        raw_body = desc
    elif isinstance(hit.get("descriptions"), list) and hit["descriptions"]:
        first_d = hit["descriptions"][0]
        if isinstance(first_d, dict):
            raw_body = first_d.get("content") or ""
    cleaned_summary = strip_html(raw_body)
    summary_text = cleaned_summary[:600] if cleaned_summary else None

    record = {
        "opportunity_id": opp_id,
        "solicitation_number": clean_text(hit.get("solicitationNumber") or d2.get("solicitationNumber")) or opp_id,
        "notice_type_code": type_code,
        "notice_type": type_label,
        "priority": "LOW",
        "signal_flags": [],
        "title": clean_text(hit.get("title") or d2.get("title")) or opp_id,
        "department": orgs["department"],
        "agency": orgs["agency"],
        "office": orgs["office"],
        "naics_codes": naics_codes,
        "psc_code": psc_code,
        "set_aside_code": set_aside_code,
        "is_small_business_set_aside": bool(set_aside_code),
        "publish_date": publish_date,
        "modified_date": modified_raw,
        "response_deadline": response_deadline,
        "days_until_deadline": days_until,
        "is_active": bool(hit.get("isActive", True)),
        "is_canceled": bool(hit.get("isCanceled") or (detail_resp or {}).get("cancelled")),
        "pop_city": clean_text(pop_city_val.get("name") if isinstance(pop_city_val, dict) else pop_city_val) or None,
        "pop_state": clean_text((pop_state_val.get("code") or pop_state_val.get("name")) if isinstance(pop_state_val, dict) else pop_state_val) or None,
        "pop_zip": clean_text(pop.get("zip")) or None,
        "pop_country": clean_text((pop_country_val.get("code") or pop_country_val.get("name")) if isinstance(pop_country_val, dict) else pop_country_val) or None,
        "primary_contact_name": contacts["primary_contact_name"] or None,
        "primary_contact_email": contacts["primary_contact_email"] or None,
        "primary_contact_phone": contacts["primary_contact_phone"] or None,
        "secondary_contact_email": contacts["secondary_contact_email"] or None,
        "award_amount_usd": parse_positive_usd(award_obj.get("amount")),
        "awardee_name": clean_text(awardee.get("name") or award_obj.get("awardeeName")) or None,
        "summary_text": summary_text,
        "opportunity_url": f"{SAM_WEB_BASE}/{urllib.parse.quote(opp_id, safe='')}/view",
    }

    priority, flags = classify_opportunity(record, now_dt)
    record["priority"] = priority
    record["signal_flags"] = flags
    record["snapshot_sha256"] = compute_snapshot_sha256(record)
    return record


def get_json(url, max_attempts=3, timeout=20):
    headers = {
        "Accept": "application/hal+json, application/json, */*",
        "User-Agent": USER_AGENT,
    }
    last_err = None
    for attempt in range(1, max_attempts + 1):
        req = urllib.request.Request(url, headers=headers, method="GET")
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                return json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as err:
            last_err = err
            if err.code in (429, 500, 502, 503, 504) and attempt < max_attempts:
                time.sleep(0.9 * attempt)
                continue
            raise
        except Exception as err:
            last_err = err
            if attempt < max_attempts:
                time.sleep(0.9 * attempt)
                continue
            raise
    raise RuntimeError(f"SAM.gov request failed: {last_err}")


def fetch_sam_opportunities(
    keyword="",
    notice_types=None,
    naics_codes=None,
    set_asides=None,
    only_active=True,
    fetch_details=True,
    limit=30,
):
    now_dt = datetime.now(timezone.utc)
    valid_types = []
    for t in notice_types or ["o", "k", "p", "r"]:
        tok = clean_text(t).lower()
        if tok in VALID_NOTICE_TYPES and tok not in valid_types:
            valid_types.append(tok)
    if not valid_types:
        valid_types = ["o", "k", "p", "r"]

    clean_naics = [re.sub(r"[^0-9]", "", clean_text(c)) for c in (naics_codes or []) if re.sub(r"[^0-9]", "", clean_text(c))]
    clean_sa = [clean_text(s).upper() for s in (set_asides or []) if clean_text(s)]
    clean_kw = clean_text(keyword)
    capped_limit = max(1, min(150, int(limit)))

    params = {
        "random": str(int(now_dt.timestamp())),
        "index": "opp",
        "page": "0",
        "sort": "-modifiedDate",
        "size": str(min(100, capped_limit)),
        "mode": "search",
    }
    if only_active:
        params["is_active"] = "true"
    if clean_kw:
        params["q"] = clean_kw
    if valid_types:
        params["notice_type"] = ",".join(valid_types)
    if clean_naics:
        params["naics"] = ",".join(clean_naics)
    if clean_sa:
        params["set_aside"] = ",".join(clean_sa)

    search_url = f"{SAM_SEARCH_URL}?{urllib.parse.urlencode(params)}"
    data = get_json(search_url)
    total_upstream = int((data.get("page") or {}).get("totalElements") or 0)
    raw_hits = (data.get("_embedded") or {}).get("results") or []

    deduped = []
    seen = set()
    for hit in raw_hits:
        oid = clean_text(hit.get("_id"))
        if not oid or oid in seen:
            continue
        seen.add(oid)
        deduped.append(hit)
        if len(deduped) >= capped_limit:
            break

    detail_errors = 0

    def enrich_one(hit):
        nonlocal detail_errors
        detail = None
        if fetch_details:
            try:
                detail = get_json(f"{SAM_DETAIL_BASE}/{urllib.parse.quote(str(hit['_id']), safe='')}", max_attempts=2)
            except Exception:
                detail_errors += 1
        return normalize_opportunity(hit, detail, now_dt)

    if fetch_details and deduped:
        with ThreadPoolExecutor(max_workers=4) as pool:
            records = list(pool.map(enrich_one, deduped))
    else:
        records = [normalize_opportunity(h, None, now_dt) for h in deduped]

    valid = [r for r in records if r]
    valid.sort(key=lambda r: (PRIORITY_RANK.get(r["priority"], 0), r["modified_date"] or ""), reverse=True)

    summary = {
        "returned_records": len(valid),
        "active_rfp_count": sum(1 for r in valid if "ACTIVE_RFP" in r["signal_flags"]),
        "presolicitation_count": sum(1 for r in valid if "EARLY_PRESOLICITATION" in r["signal_flags"]),
        "small_business_set_aside_count": sum(1 for r in valid if r["is_small_business_set_aside"]),
        "direct_email_count": sum(1 for r in valid if r["primary_contact_email"]),
        "urgent_deadline_count": sum(1 for r in valid if "URGENT_DEADLINE" in r["signal_flags"]),
        "high_priority_count": sum(1 for r in valid if r["priority"] == "HIGH"),
        "detail_fetch_errors": detail_errors,
        "total_matching_upstream": total_upstream,
        "queried_at_utc": now_dt.strftime("%Y-%m-%dT%H:%M:%SZ"),
    }
    return {"summary": summary, "records": valid}


def render_markdown(result):
    s = result["summary"]
    lines = [
        "# US SAM.gov Federal Contract Opportunities Brief",
        "",
        f"- **Queried (UTC)**: `{s['queried_at_utc']}`",
        f"- **Returned**: `{s['returned_records']}` (of `{s['total_matching_upstream']}` active upstream matches)",
        f"- **Active RFPs**: `{s['active_rfp_count']}` | **Presolicitations/Sources Sought**: `{s['presolicitation_count']}` | **Small Biz Set-Asides**: `{s['small_business_set_aside_count']}` | **Direct CO Emails**: `{s['direct_email_count']}`",
        "",
        "| Priority | Type | Solicitation & Title | Department | Set-Aside | NAICS | Deadline | Days Left | CO Email |",
        "| --- | --- | --- | --- | --- | --- | --- | --- | --- |",
    ]
    for r in result["records"]:
        safe_title = r["title"].replace("|", "/")[:64]
        link_cell = f"[{r['solicitation_number']}]({r['opportunity_url']}) — {safe_title}"
        dept = (r["agency"] or r["department"] or "n/a").replace("|", "/")[:32]
        naics_str = ",".join(r["naics_codes"][:2]) or "n/a"
        days_str = str(r["days_until_deadline"]) if r["days_until_deadline"] is not None else "n/a"
        email_str = (r["primary_contact_email"] or "n/a").replace("|", "/")[:36]
        lines.append(
            f"| `{r['priority']}` | `{r['notice_type_code'] or 'n/a'}` | {link_cell} | {dept} | `{r['set_aside_code'] or 'Open'}` | `{naics_str}` | `{r['response_deadline'] or 'n/a'}` | `{days_str}` | `{email_str}` |"
        )
    lines.extend(
        [
            "",
            "---",
            f"Need hosted scheduling, webhook alerts, MCP integration, and automated CRM sync? Run the hosted Apify Actor: {APIFY_ACTOR_URL}",
            f"Built by Past Light — {PASTLIGHT_URL}",
        ]
    )
    return "\n".join(lines) + "\n"


def parse_args(argv=None):
    parser = argparse.ArgumentParser(
        prog="fetch_sam_opps.py",
        description="Fetch live US federal contract opportunities from official SAM.gov public APIs (no API key).",
    )
    parser.add_argument("--keyword", default="")
    parser.add_argument("--types", default="o,k,p,r")
    parser.add_argument("--naics", default="")
    parser.add_argument("--set-asides", default="")
    parser.add_argument("--include-inactive", action="store_true")
    parser.add_argument("--no-details", action="store_true")
    parser.add_argument("--limit", type=int, default=25)
    parser.add_argument("--json", action="store_true", dest="as_json")
    parser.add_argument("--out", default="")
    return parser.parse_args(argv)


def main(argv=None):
    args = parse_args(argv)
    types = [x.strip() for x in args.types.split(",") if x.strip()]
    naics = [x.strip() for x in args.naics.split(",") if x.strip()]
    set_asides = [x.strip() for x in args.set_asides.split(",") if x.strip()]
    result = fetch_sam_opportunities(
        keyword=args.keyword,
        notice_types=types,
        naics_codes=naics,
        set_asides=set_asides,
        only_active=not args.include_inactive,
        fetch_details=not args.no_details,
        limit=args.limit,
    )
    output = json.dumps(result, indent=2) + "\n" if args.as_json else render_markdown(result)
    if args.out:
        with open(args.out, "w", encoding="utf-8") as fh:
            fh.write(output)
    else:
        sys.stdout.write(output)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
