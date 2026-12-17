# SAM.gov Federal Contracts & RFP Monitor — Open-Source CLI, Daily Live Index & n8n Workflow

Track **live US federal contract opportunities, active RFPs, Combined Synopsis/Solicitations, Sources Sought, Small Business Set-Asides (`SBA`, `8A`, `SDVOSBC`, `WOSB`, `HZC`), NAICS/PSC codes, and Contracting Officer direct emails** straight from official public **SAM.gov** APIs — **zero API key, zero login, zero dependencies**.

- **Daily Auto-Updated Live Index**: Browse [`LIVE-SAM-OPPORTUNITIES.md`](./LIVE-SAM-OPPORTUNITIES.md) (refreshed daily at `08:25 UTC` via GitHub Actions).
- **Hosted Cloud API / MCP / Scheduled Runs**: **[SAM.gov Federal Contracts & RFP Monitor on Apify](https://apify.com/zhengheee/sam-gov-contracts-diff)**
- **Built by**: [Past Light](https://pastlight.dev/)

## Quick Start (Zero-Dependency Python 3 CLI)

```bash
python fetch_sam_opps.py --limit 25
```

Filter for Small Business Set-Asides (`SBA`) in IT Services (`NAICS 541512`) or cybersecurity keywords:

```bash
python fetch_sam_opps.py --naics 541512 --set-asides SBA --keyword cybersecurity --json
```

Generate a daily GovCon capture brief Markdown file:

```bash
python fetch_sam_opps.py --types o,k,p,r --limit 30 --out sam-brief.md
```

## Import the 5-Node n8n Alert Workflow

1. Open n8n -> **Workflows** -> **Import from File** -> select [`n8n-sam-contracts-alert.json`](./n8n-sam-contracts-alert.json).
2. Set two environment variables:
   - `APIFY_API_TOKEN`: your Apify personal token (calls `zhengheee~sam-gov-contracts-diff`).
   - `ALERT_WEBHOOK_URL`: Slack Incoming Webhook, Microsoft Teams, Discord, or CRM capture webhook.
3. Customize `keyword`, `naicsCodes`, `setAsides`, and `noticeTypes` inside **Run Apify SAM.gov Contracts Diff**.
4. Activate the workflow for automated daily `HIGH`-priority RFP & CO contact alerts with SHA-256 diff hashes.

## Full US Federal GovCon Data Trilogy by Past Light

1. **Active RFPs & Solicitations (SAM.gov — this repo)**: `https://apify.com/zhengheee/sam-gov-contracts-diff`
2. **Post-Award Federal Contracts & Recompete Radar (USAspending)**: `https://apify.com/zhengheee/us-govcon-awards-diff`
3. **Federal Non-Dilutive Grants & SBIR (Grants.gov)**: `https://apify.com/zhengheee/us-grants-funding-diff`

## License

MIT — see [LICENSE](./LICENSE).
