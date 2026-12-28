JUJUBOT 6.0 — ACCURACY + REACH

1. Unzip this archive. Open https://github.com/jujuiu111/jujubot.
2. In the repository root, upload/replace ONLY main.py and config.json
   together. Do not upload this ZIP or an enclosing folder.
3. Open .github/workflows/jujubot.yml in GitHub. Click the pencil/Edit,
   replace its entire contents with the text of workflow/jujubot.yml
   from this ZIP, then commit to main. Do not put jujubot.yml in the root.
   This workflow retains the existing schedule, test/dry-run/alerts modes,
   and Discord secret. It persists the new board_health.json state.
4. Leave seen_jobs.json and the DISCORD_WEBHOOK_URL secret unchanged.
5. Actions -> JujuBot Internship Scanner -> Run workflow -> test.
6. Run dry-run and read the final summary. If it shows zero matches,
   that does not mean the webhook failed. Use alerts for normal operation.

645 configured boards, not 645 verified boards: 302 Ashby, 286 Greenhouse,
36 Lever, 13 Workday, 8 SmartRecruiters.
Many newly added board identifiers were collected from community ATS lists
and YC company data; they may be outdated or ambiguous. Use the next live
dry-run to identify failures. The 404s from the previous dry-run are
mostly scheduled for slower checks, not claimed fixed. Three candidate
endpoint corrections were made for Hex, Quizlet and Cerebras; the Browser
Company slug is URL encoded. No direct live validation of these endpoints
has been performed in this environment.

Fast-priority sources scan on the existing 15-minute schedule. Lower-
priority boards scan in staggered 30-minute slots, and Workday / known
404 boards in staggered hourly slots; actual GitHub schedule times can
vary. Manual dry-runs attempt all configured boards unless in cooldown.
Workday is serialized with a pause between calls, limited page count,
and stops immediately on HTTP 429. The server's Retry-After header is
honored with a minimum 60-minute cooldown saved in board_health.json.
Do not rerun repeatedly during cooldown.

Freshness: max seven days; unknown dates skipped. Greenhouse first
published, Ashby last published, Lever created, SmartRecruiters released,
Workday calendar-day label. These dates have different semantics and may
not prove the first publication date. Verified May 2029 windows are
prioritized over unknown ones, which still need manual review.
No claims of confirmed eligibility without reading the posting.
Tested locally using mocked endpoints and sample job descriptions.
