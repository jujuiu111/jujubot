JUJUBOT 7 — DATA-FIRST + JAPAN + HEALTH REPORT

1. Unzip JujuBot_V7.zip. Upload ONLY main.py and config.json together
   to the ROOT of github.com/jujuiu111/jujubot, replacing existing copies.
2. IMPORTANT: in GitHub navigate to .github/workflows/jujubot.yml.
   Open the pencil editor and replace its ENTIRE contents with the
   text of workflow/jujubot.yml included here. Commit to main.
   The root upload alone is not sufficient. The workflow adds status mode,
   extends the timeout, and persists the new board_health.json state.
3. Do not replace seen_jobs.json or your DISCORD_WEBHOOK_URL secret.
4. Actions -> JujuBot Internship Scanner -> Run workflow -> test.
5. Run dry-run, then status. Status sends the latest saved scan snapshot,
   even if there were zero opportunities. Normal alert runs send one daily
   check-in on their first successful scheduled scan of the Pacific date.
   Dry-run does not send Discord messages or mark jobs as seen.
6. Run alerts, then leave the schedule enabled. Scheduled jobs may be delayed.

660 configured company boards, with 15 additional Japan-related employer
boards identified from public career URLs. Existing global boards now also
accept Japanese locations and localized AI/data titles. Match English
language evidence or an explicitly Japanese-not-required environment; labels
are not guarantees of proficiency eligibility. Existing authorization
requirements are accepted, sponsor offers are not automatically excluded
(Japanese citizenship means no Japanese employment visa is needed). Jobs
requiring high Japanese proficiency, current Japan residency, or long
internships are marked for review. Verify actual term dates, work locations,
eligibility and paid status before applying.

Data-first default: data science, data analytics, data engineering,
business intelligence, applied AI/ML, research and specialist AI software.
General SWE, engineering, strategy, business analyst and PM internships are
not selected. AI-specific SWE is still allowed based on title. Generic
research internships require substantive evidence of AI/data work. Same-day
matches first, then data-specific roles, stated 2029 eligibility, startup
priority, recency. Seven-day cutoff remains; unknown dates excluded.

The four known false positives (CLEAR, Hadrian, Intuitive and Bosch research)
were addressed using local example-text fixtures, not live API tests.
New boards not independently polled here; some may fail or have no
internships. Workday rate limits continue to be respected. Status counts
are snapshots, not an aggregate of a full day. A manual status run only
reports the last saved snapshot, not a new scan.

Additional Japan program pages (manual watchlist; not automated, because
there is no validated public dated jobs feed integrated for them):
Mercari: https://careers.mercari.com/hiring/
SmartNews: https://careers.smartnews.com/en/
Preferred Networks: https://www.preferred.jp/en/careers/internship
HENNGE: https://recruit.hennge.com/en/gip/
Sakana AI: https://sakana.ai/careers/
Money Forward: https://recruit.moneyforward.com/en/
Diverta: https://en-career.diverta.co.jp/global-internship
Woven by Toyota program rules: https://woven.toyota/en/careers/internship
