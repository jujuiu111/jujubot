# JujuBot V8 — setup and operating guide

## Start here

V8 keeps all 660 existing boards, the seven-day freshness rule, the data/AI/ML-first filters, May 2029 graduation date, the bilingual Japan filters, the existing Discord webhook and alert history. The files `seen_jobs.json` and `board_health.json` are **not replaced by this upgrade**. Discovered boards are maintained separately in `discovered_boards.json`.

## Manual install from the ZIP (GitHub write permission was unavailable)

Unzip the package. In your repository root, upload main.py, expansion.py, config.json, README.md, and V8_SETUP.md together and commit. Do not upload the ZIP itself. Do not overwrite seen_jobs.json or board_health.json. Then open the existing .github/workflows/jujubot.yml in GitHub, click the pencil, and replace its contents with workflow/jujubot.yml from the ZIP. Commit to main. You can upload tests/ and integrations/ as well, or keep the private integration setup code locally. They do not contain secrets.

Once the files are installed on main:

1. Actions → JujuBot Internship Scanner → Run workflow → **test**. Expect the familiar pink preview card.
2. Run **discover-dry-run**. This reads public sources and validates a limited number of candidates, but doesn't save new boards. Review “Discovery” logs. It does make real public network requests, so don't run repeatedly.
3. Run **discover**. This saves validated additions and queued candidates to discovered_boards.json, without posting alerts.
4. Run **dry-run**. Confirm the filters and source health in the logs. Dry-run now leaves the real scan and alert state untouched.
5. Run **alerts**. This is the only scan mode that delivers qualifying alerts and records their IDs.
6. Run **status**. Confirm the last successful alert scan, counts, and overdue indicator.

The regular workflow requests runs at :11, :26, :41 and :56 each hour. A separate schedule at 15:43 UTC (7:43 AM PST / 8:43 AM PDT) runs the daily discovery job. GitHub can delay/drop scheduled events; this is not a real-time guarantee.

## What the discovery process does

- Reads the public Simplify/Pitt CSC and austinLorenzMccoy Summer 2027 repositories, your own Early Career Radar JSON, and public YC, a16z and Sequoia pages.
- Extracts explicit ATS links from public lists; uses the original employer board, not a copied job description. Supported boards: Ashby, Greenhouse, Lever, SmartRecruiters and Workday.
- Takes the official company websites from Early Career Radar's public company archive, and checks a small rotating set for career links, respecting robots.txt, public HTTPS, no redirects, page size and request limits. This does not guess ATS tenants.
- Validates the API schema even when there are no jobs, queues failures with backoff and only adds successful boards. Up to 40 validation attempts and six company website checks per discovery, with at most one Workday validation; rate limits halt validation. Actual yield may be zero.
- Never deletes the hand-curated config or treats a listing's GitHub appearance as its publication date.
- Public portfolio HTML may not expose ATS links, and not every company uses one of the five supported providers. For unsupported employers, use the public source manually; no claim of comprehensive coverage. More vetted source URLs can be added to SOURCES in expansion.py. Pear, Accel, General Catalyst, SkyDeck, First Round and Japan VC directories aren't yet independent parsers; they can be added after identifying permission-compatible feeds/career links.

## Scheduling and Workday

Each board has last-attempt, last-success, repeated-failure and retry-after state. The oldest attempts are scheduled first. Default intervals: 30 minutes for most boards unless the original config specifies a different interval; Workday is at least 180 minutes. Caps per run: 700 regular and four Workday boards; a skipped board remains eligible for later runs. Workday 429s are respected by both discovery and scanning. Adjust budgets conservatively. Larger coverage means longer scanning cycles; no source has a guaranteed refresh interval.

Use Actions → last successful run → Run JujuBot for rejection counts, source failures, page caps and added boards. A status run reports saved health; it isn't itself a scan.

## Optional Discord routing

Keep your current DISCORD_WEBHOOK_URL as the default; nothing is required to migrate. Discord channel → Edit Channel → Integrations → Webhooks → New Webhook. Add the optional URLs to **GitHub Settings → Secrets and variables → Actions → New repository secret** (never commit a webhook URL).

| Secret | Destination |
| --- | --- |
| DISCORD_DATA_WEBHOOK_URL | #data-science |
| DISCORD_AI_WEBHOOK_URL | #ai-ml-research |
| DISCORD_JAPAN_WEBHOOK_URL | #tokyo-internships |
| DISCORD_STARTUP_WEBHOOK_URL | #startup-opportunities (non-data/AI startup-priority roles only; routing is exclusive) |
| DISCORD_REVIEW_WEBHOOK_URL | #daily-digest or #review-needed (undated unseen matches, explicitly marked unverified) |
| DISCORD_HEALTH_WEBHOOK_URL | #bot-health |

Known-date alerts fall back to the original webhook if a designated channel isn't configured; an undated match never falls back to the normal channel. Japan takes precedence over data; otherwise data takes precedence over startup. Review alerts can be sent throughout the day, not a timed daily digest. No duplicate broadcasts to multiple channels. Score rewards role relevance, freshness, eligibility evidence, known geography, board priority, and stated compensation; it is a heuristic, not a probability of hiring. Date verification and hard exclusions still take precedence. Exact native IDs and normalized employer/title/location are used for future duplicate detection; translations and legacy alerts may still require manual review.

## Independent watchdog (optional; needed for recovery from GitHub scheduler misses)

1. Create a **fine-grained GitHub personal access token** restricted to the JujuBot repository with Actions read/write and Contents read permissions; select an expiry. Never paste it into chat, source code, or logs.
2. Open https://script.google.com, create a private Apps Script project, paste the contents of integrations/watchdog.gs.
3. Project Settings → Script Properties → add GITHUB_TOKEN with the token value.
4. Run installWatchdog once, approve the requested permissions. Run watchdog once to verify. It checks scan timestamp every ~15 minutes and dispatches alerts when stale (>45 minutes), unless a workflow is already active or a recovery was requested in the last 45 minutes.
5. Keep the project private and renew the token before expiry. Apps Script triggers can themselves be delayed or quota-limited; no guarantee of exact recovery. No external watchdog is active until YOU install it.

## Optional personal Handshake notifications

Use Handshake's own saved searches with daily email alerts for Data Science, ML, Applied Scientist, AI Research, Analytics and Data Engineering. Do not scrape Handshake or provide account cookies. Its terms restrict bulk automated collection and redistribution. The private Apps Script includes a narrow personal-notification helper:

- Create Gmail label JujuBot/Handshake and apply it only to selected saved-search email threads you want reviewed.
- Set PRIVATE_HANDSHAKE_WEBHOOK_URL as a script property for a Discord channel that only you can see, NOT in the GitHub repository.
- Run installHandshakeDigest if desired and authorize Gmail access; it checks selected recent threads hourly, extracts direct Handshake job links when notification text contains a relevant role keyword, and marks reviewed threads. It does not sign into Handshake, collect descriptions, or send private data to GitHub. Match is by notification, not by job; forwarded tracking links may be missed. New replies to already labeled threads may need manual relabeling. Inspect individual job eligibility inside Handshake. You can skip this entirely.
- If you do not want Gmail permissions for your watchdog, create a separate Apps Script project with only the watchdog functions and omit the Gmail functions.

## Tests and limitations

Run `python -m unittest discover -s tests -v`. Tests use fixture HTML/JSON and mock API responses, not a large live crawl. Source layouts, ATS pages and APIs may change; check the first actual discovery and scan. Workday, SmartRecruiters and other feeds can paginate or omit date fields; review alerts are intentionally not presented as verified fresh. Strict graduation/degree and language checks remain heuristic. No tool can guarantee an internship or complete coverage.

