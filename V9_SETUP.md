# JujuBot V9 — reliability and recall

## Already configured in the workflow
- Backup schedules at minutes 7, 22, 37, and 52 UTC.
- Priority 3 boards default to 15 min, priority 2 to 30 min, priority 1 to 60 min; explicit existing per-board intervals remain authoritative. Workday is separate and slower.
- Scheduled and externally triggered scheduled-alerts scans honor the board intervals and rate limits. Manual alerts mode checks due and non-due boards, respecting backoffs.
- The workflow checks out the latest default branch after acquiring its concurrency slot, runs regression tests first, and commits only state changes after each scan.
- The existing Discord secrets, seen history, company configuration and discovery state are retained.

## Alert categories
- Primary: strong title match, with 24-hour postings ranked first.
- Secondary: plausible technology, research, product, analytics, or similar internship titles with specific technical responsibilities in their descriptions. Sent to the review webhook, or the main webhook if none exists.
- Unknown date: first observation is tracked and the card explicitly says publication date unverified; a board listing does not prove a role was newly posted. Unknown dates from SmartRecruiters and Workday are no longer silently discarded before review.
- Catch-up: strong title matches with known dates 8–14 days old, limited to eight per day in one digest. No deletion of previously sent IDs.
- Hard location, season and graduation/degree exclusions remain; preferred graduation windows can be labeled for review instead of automatically excluded.
- Workday 429 stops that scan's Workday requests, records tenant-specific backoff and honors Retry-After. Repeated cross-tenant errors or explicit retry guidance trigger an overall cooldown. Other ATS platforms remain available.

## Independent scheduler
The repository contains scripts/dispatch_scan.py. GitHub's native schedule is still best effort; adding an independent host reduces missed triggers, not GitHub runner queue delays.

1. Use an always-on machine or a scheduler capable of running Python every 15 minutes.
2. In GitHub, create a fine-grained token scoped to jujuiu111/jujubot with Actions read/write and Contents read access, and set an expiration. Store it in the scheduler's secret environment as JUJUBOT_GITHUB_TOKEN. Never put the token in the repository or share it in chat.
3. Run `python3 scripts/dispatch_scan.py` every 15 minutes. It checks for an already queued/running workflow and a recent successful scan, then dispatches the workflow with mode scheduled-alerts if needed.
   On an always-on Linux host, the crontab timing is `*/15 * * * *`; configure the environment via the host's secure credential mechanism. Use an absolute script path.
4. Confirm the scheduler logs show dispatch acceptance and GitHub Actions logs show actual successful scans. A dispatch is not a completed scan.
The independent trigger is not active until a host and token are configured. Do not keep a laptop awake solely for this if you can use an always-on service.

## Observe / verify
Open Actions > JujuBot Internship Scanner > Run workflow > dry-run to inspect live matches without sending; use alerts for a real manual scan. status shows the most recent saved scan. test sends a sample embed only.
Health status and log lines expose counts by tier, platform, rejections, near-miss examples, and gaps between successful scans. A gap report is sent on recovery, at most once per day. An independent watchdog should check board_health.json last_successful_scan; the in-workflow gap report cannot report until GitHub runs again.
Run local offline tests with `python -m unittest discover -s tests -v`.
