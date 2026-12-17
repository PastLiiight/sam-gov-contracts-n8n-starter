import argparse
import os
import sys

from fetch_sam_opps import APIFY_ACTOR_URL, PASTLIGHT_URL, fetch_sam_opportunities


def build_live_index(limit=30):
    result = fetch_sam_opportunities(
        notice_types=["o", "k", "p", "r"],
        only_active=True,
        fetch_details=True,
        limit=limit,
    )
    s = result["summary"]
    records = result["records"]

    lines = [
        "# Live US Federal Contract Opportunities & RFPs Index (SAM.gov)",
        "",
        "Automatically refreshed daily at **08:25 UTC** directly from official `sam.gov/api/prod/sgs/v1/search/` + `sam.gov/api/prod/opps/v2/opportunities/{id}` public APIs (zero API keys, zero login, zero HTML scraping).",
        "",
        f"- **Last Refreshed (UTC)**: `{s['queried_at_utc']}`",
        f"- **Active Upstream Federal Solicitations**: `{s['total_matching_upstream']}`",
        f"- **Snapshot Coverage**: `{s['returned_records']}` latest modified opportunities",
        f"- **High Priority**: `{s['high_priority_count']}` | **Active RFPs**: `{s['active_rfp_count']}` | **Small Biz Set-Asides**: `{s['small_business_set_aside_count']}` | **Direct CO Emails**: `{s['direct_email_count']}`",
        "",
        f"> Need NAICS/set-aside filtering, scheduled cloud runs, MCP tools, or Slack/HubSpot GovCon capture alerts? Run the hosted Apify Actor: **[{APIFY_ACTOR_URL}]({APIFY_ACTOR_URL})**",
        "",
        "## Latest Active SAM.gov Solicitations & RFPs",
        "",
        "| Priority | Type | Solicitation & Title | Agency / Dept | Set-Aside | NAICS | Deadline | Days Left | State | CO Email | SHA-256 (12) |",
        "| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |",
    ]

    for r in records:
        safe_title = r["title"].replace("|", "/").replace("\n", " ")[:60]
        opp_link = f"[{r['solicitation_number']}]({r['opportunity_url']}) — {safe_title}"
        agency = (r["agency"] or r["department"] or "n/a").replace("|", "/")[:30]
        naics_str = ",".join(r["naics_codes"][:2]) or "n/a"
        days_str = str(r["days_until_deadline"]) if r["days_until_deadline"] is not None else "n/a"
        state_str = r["pop_state"] or "n/a"
        email_str = (r["primary_contact_email"] or "n/a").replace("|", "/")[:34]
        lines.append(
            f"| `{r['priority']}` | `{r['notice_type_code'] or 'n/a'}` | {opp_link} | {agency} | `{r['set_aside_code'] or 'Open'}` | `{naics_str}` | `{r['response_deadline'] or 'n/a'}` | `{days_str}` | `{state_str}` | `{email_str}` | `{r['snapshot_sha256'][:12]}` |"
        )

    lines.extend(
        [
            "",
            "## Priority Signal Definitions",
            "",
            "- `ACTIVE_RFP`: Active Solicitation (`o`) or Combined Synopsis/Solicitation (`k`).",
            "- `EARLY_PRESOLICITATION`: Presolicitation (`p`) or Sources Sought (`r`) for early capture shaping.",
            "- `SMALL_BUSINESS_SET_ASIDE`: Reserved for SBA, 8(a), SDVOSB, WOSB, HUBZone, or other small-business cohorts.",
            "- `URGENT_DEADLINE`: Response due within 14 days.",
            "- `DIRECT_CO_EMAIL`: Includes verified Contracting Officer email address.",
            "- `NEWLY_MODIFIED`: Published or amended within the last 72 hours.",
            "",
            "---",
            f"Hosted API & n8n Actor: {APIFY_ACTOR_URL} | Past Light: {PASTLIGHT_URL}",
        ]
    )
    return "\n".join(lines) + "\n"


def parse_args(argv=None):
    parser = argparse.ArgumentParser(
        prog="update_index.py",
        description="Regenerate LIVE-SAM-OPPORTUNITIES.md from official SAM.gov public APIs.",
    )
    parser.add_argument("--output", default="LIVE-SAM-OPPORTUNITIES.md")
    parser.add_argument("--limit", type=int, default=30)
    return parser.parse_args(argv)


def main(argv=None):
    args = parse_args(argv)
    content = build_live_index(limit=args.limit)
    out_dir = os.path.dirname(os.path.abspath(args.output))
    if out_dir:
        os.makedirs(out_dir, exist_ok=True)
    with open(args.output, "w", encoding="utf-8") as fh:
        fh.write(content)
    sys.stdout.write(f"Wrote {args.output} ({len(content)} bytes)\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
