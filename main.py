            match["posted"] = posted
            pending[key] = (job, match)

    if failures == len(CONFIG["boards"]):
        raise RuntimeError(
            "All job boards failed."
        )

    print(f"Freshness filter: skipped {stale_dates} older and {unknown_dates} undated matches.")
    print(f"Found {len(pending)} unseen matching internships within {CONFIG.get('max_post_age_days', 7)} days.")
    # Newest postings first, so same-day opportunities rise to the top.
    pending = dict(sorted(pending.items(), key=lambda x: x[1][1]["posted"], reverse=True))

    if args.dry_run:

        for job, match in pending.values():
            print(json.dumps(format_message(job, match), ensure_ascii=False, indent=2))
            print("-" * 40)

        return

    limit = CONFIG["max_alerts_per_run"]

    for key, (job, match) in list(
        pending.items()
    )[:limit]:

        message = format_message(job, match)

        send_discord(message)

        seen.add(key)
        save_seen(seen)

        print(
            f"Alert sent: {job['title']} "
            f"at {job['company']}"
        )

        time.sleep(0.6)


if __name__ == "__main__":
    main()
