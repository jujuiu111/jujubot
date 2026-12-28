JUJUBOT EXPANSION
Replace main.py and config.json together in the root of jujuiu111/jujubot.
Do not replace seen_jobs.json, your Discord webhook secret, or the existing workflow.
Unzip this archive before uploading. GitHub -> Add file -> Upload files -> Commit changes.
Then Actions -> JujuBot Internship Scanner -> Run workflow -> mode test.
The test must deliver a sample card and log a Discord channel ID and message ID.
If you do not see it, verify the intended channel's webhook in Discord settings and
check that the repository secret DISCORD_WEBHOOK_URL matches the current webhook.
Never share the webhook URL. Dry-run prints candidates and never sends alerts.
Alerts mode posts only new, eligible-looking, recent matches.
Scheduled runs still use alerts mode.

283 configured boards (126 Greenhouse, 123 Ashby, 21 Lever, 13 Workday).
Startup candidates come from public board directories and selected YC/VC portfolios.
Some board slugs may be obsolete, unavailable, or ambiguous; not all were live-tested.
Workday uses publicly accessible career-site endpoints, which are unofficial and may change.
Workday dates are reported calendar-day labels, not exact first-publication timestamps.
Other date sources vary (Greenhouse first-published, Ashby last-published, Lever created).
Unknown ages are skipped. A company can have zero qualifying internships.
The 7-day maximum, target year 2027, graduation 2029, and location preferences are retained.
Same-day matches first, then startup priority, then recency. 15 alerts per run.
No additional packages are needed. Local tests used mocked endpoints and Discord.
