
import argparse
import hashlib
import html
import json
import os
import re
import time

from datetime import datetime, timezone, timedelta
from zoneinfo import ZoneInfo
from pathlib import Path
from urllib.request import Request, urlopen
from urllib.parse import urlsplit, urlunsplit, parse_qsl, urlencode, quote
from urllib.error import HTTPError, URLError


ROOT = Path(__file__).resolve().parent
CONFIG = json.loads(
    (ROOT / "config.json").read_text()
)
STATE = ROOT / "seen_jobs.json"


# ----------------------------------------
# Fetch public job board data
# ----------------------------------------

def fetch_json(url):
    request = Request(
        url,
        headers={
            "User-Agent": "JujuBot/1.0",
            "Accept": "application/json"
        }
    )

    with urlopen(request, timeout=25) as response:
        return json.load(response)


def clean_text(text):
    text = html.unescape(text or "")
    text = re.sub(r"<[^>]*>", " ", text)
    return re.sub(r"\s+", " ", text).strip()


# ----------------------------------------
# Standardize jobs from different sources
# ----------------------------------------

def get_jobs(board):
    company = board["company"]
    platform = board["platform"]
    slug = board["slug"]
    jobs = []

    if platform == "greenhouse":

        url = (
            "https://boards-api.greenhouse.io"
            f"/v1/boards/{slug}/jobs?content=true"
        )

        data = fetch_json(url)

        for job in data["jobs"]:
            jobs.append({
                "company": company,
                "title": job["title"],
                "location": (
                    job.get("location") or {}
                ).get("name", ""),
                "description": clean_text(
                    job.get("content", "")
                ),
                "url": job.get("absolute_url", ""),
                "employment": "",
                "posted_raw": job.get("first_published"),
                "date_source": "First published",
                "detail_url": f"https://boards-api.greenhouse.io/v1/boards/{slug}/jobs/{job['id']}"
            })

    elif platform == "ashby":

        url = (
            "https://api.ashbyhq.com"
            f"/posting-api/job-board/{slug}"
        )

        data = fetch_json(url)

        for job in data["jobs"]:

            if not job.get("isListed", True):
                continue

            locations = [job.get("location", "")]

            locations += [
                item.get("location", "")
                for item in job.get(
                    "secondaryLocations", []
                )
            ]

            jobs.append({
                "company": company,
                "title": job["title"],
                "location": "; ".join(
                    filter(None, locations)
                ),
                "description": clean_text(
                    job.get("descriptionPlain")
                    or job.get("descriptionHtml")
                ),
                "url": job.get("jobUrl", ""),
                "employment": job.get(
                    "employmentType", ""
                ) or "",
                "posted_raw": job.get("publishedAt"),
                "date_source": "Last published"
            })

    elif platform == "lever":

        url = (
            "https://api.lever.co/v0/postings/"
            f"{slug}?mode=json"
        )

        data = fetch_json(url)

        for job in data:
            categories = job.get("categories") or {}

            locations = [
                categories.get("location", "")
            ]

            locations += (
                categories.get("allLocations") or []
            )

            description = (
                job.get("descriptionPlain") or ""
            )

            for section in job.get("lists") or []:
                description += " " + clean_text(
                    section.get("content", "")
                )
            description += " " + clean_text(job.get("additionalPlain") or job.get("additional"))

            jobs.append({
                "company": company,
                "title": job["text"],
                "location": "; ".join(
                    dict.fromkeys(
                        filter(None, locations)
                    )
                ),
                "description": description,
                "url": job.get("hostedUrl", ""),
                "employment": categories.get(
                    "commitment", ""
                ) or "",
                "posted_raw": job.get("createdAt"),
                "date_source": "Listing created"
            })

    return [
        job for job in jobs
        if job["url"].startswith("https://")
    ]


# ----------------------------------------
# Personalized internship filtering
# ----------------------------------------

def contains_term(text, term):
    pattern = (
        r"(?<!\w)"
        + re.escape(term.lower())
        + r"(?!\w)"
    )
    return bool(
        re.search(pattern, text.lower())
    )


def match_job(job):

    title = job["title"].lower()
    location = job["location"].lower()
    employment = job["employment"].lower()

    # Only internships and co-ops
    if not re.search(
        r"\b(?:intern(?:ship)?s?|co[- ]?op)\b",
        title + " " + employment
    ):
        return None

    # Match your preferred roles
    matched_terms = [
        term
        for term in CONFIG["role_terms"]
        if contains_term(title, term)
    ]

    if not matched_terms:
        return None

    # Avoid explicitly off-season internships
    if "summer" not in title:
        if re.search(
            r"\b(winter|spring|fall|autumn)\b",
            title
        ):
            return None

    # Avoid summer internships for another year
    target_year = str(CONFIG["target_year"])

    explicit_year = re.search(
        r"\bsummer\s+20\d{2}\b", title
    )

    if explicit_year and target_year not in title:
        return None

    # Match preferred locations
    location_match = any(
        contains_term(location, city)
        for city in CONFIG["locations"]
    )

    remote_match = (
        CONFIG["allow_remote"]
        and contains_term(location, "remote")
    )

    unknown_location = location.strip() in [
        "",
        "united states",
        "usa",
        "us",
        "california",
        "japan"
    ]

    if not (
        location_match
        or remote_match
        or unknown_location
    ):
        return None

    # Exclude clearly graduate-only titles; never reject merely because
    # a description mentions graduate degrees as one of several options.
    if re.search(r"\(\s*(?:ph\.?d\.?|doctoral|mba|master'?s)\s*(?:only)?\s*\)|\b(?:ph\.?d\.?|doctoral|mba|master'?s)\s+(?:research\s+)?intern\b|\bintern(?:ship)?\s*[-–—:]\s*(?:ph\.?d\.?|doctoral|mba|master'?s)\b", title):
        return None

    grad_status, grad_note = graduation_review(job["description"])
    if grad_status == "excluded":
        return None

    notes = []
    if unknown_location:
        notes.append("Exact location needs review")

    summer = re.search(rf"\bsummer\s+{target_year}\b", title + " " + job["description"], re.I)
    term = f"Summer {target_year}" if summer else "Confirm internship dates"

    return {
        "terms": matched_terms,
        "notes": notes,
        "grad_status": grad_status,
        "grad_note": grad_note,
        "term": term,
    }


def graduation_review(description):
    """Use only explicit graduation-date language; fuzzy mentions stay unverified."""
    year = int(CONFIG["graduation_year"])
    text = clean_text(description)
    prefix = r"\b(?:graduat(?:ion date|ion|ing|e)|class of)\b(?:\s+date)?"
    date = r"(?:Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|Jun(?:e)?|Jul(?:y)?|Aug(?:ust)?|Sep(?:tember)?|Oct(?:ober)?|Nov(?:ember)?|Dec(?:ember)?|Spring|Summer|Fall|Winter)?\.?\s*(20\d{2})"
    span = re.search(prefix + r"\s+(?:date\s+)?(?:between|from)\s+" + date + r"\s*(?:[-–—]|to|and|through)\s*" + date, text, re.I)
    if span:
        lo, hi = map(int, span.groups())
        if lo <= hi:
            if year < lo or year > hi:
                return "excluded", span.group(0)
            return "year listed", span.group(0)
    before = re.search(prefix + r"\s+(?:before|by|no later than)\s+" + date, text, re.I)
    if before:
        if year > int(before.group(1)):
            return "excluded", before.group(0)
        return "review", before.group(0)
    after = re.search(prefix + r"\s+(?:after|no earlier than)\s+" + date, text, re.I)
    if after:
        if year < int(after.group(1)):
            return "excluded", after.group(0)
        return "review", after.group(0)
    return "review", "No clear graduation window found; check the original posting."


def parse_posted(raw):
    """Parse actual publication/creation metadata, never a modification date."""
    if raw is None or isinstance(raw, bool):
        return None
    try:
        if isinstance(raw, (int, float)) or (isinstance(raw, str) and raw.isdigit()):
            value = float(raw)
            if value > 1e11:
                value /= 1000
            dt = datetime.fromtimestamp(value, timezone.utc)
        else:
            dt = datetime.fromisoformat(raw.replace("Z", "+00:00"))
            if dt.tzinfo is None:
                return None
            dt = dt.astimezone(timezone.utc)
        return dt
    except (TypeError, ValueError, AttributeError, OverflowError, OSError):
        return None


def freshness(job, now=None):
    now = now or datetime.now(timezone.utc)
    posted = parse_posted(job.get("posted_raw"))
    if posted is None and job.get("detail_url"):
        try:
            posted = parse_posted(fetch_json(job["detail_url"]).get("first_published"))
        except (HTTPError, URLError, TimeoutError, ValueError, KeyError):
            posted = None
    if posted is None or posted > now + timedelta(minutes=5):
        return "unknown", None
    max_days = int(CONFIG.get("max_post_age_days", 7))
    if now - posted > timedelta(days=max_days):
        return "stale", posted
    return "fresh", posted


# ----------------------------------------
# Prevent duplicate notifications
# ----------------------------------------

def job_id(job):

    parts = urlsplit(job["url"])

    canonical_url = urlunsplit((
        parts.scheme,
        parts.netloc,
        parts.path.rstrip("/"),
        "",
        ""
    ))

    return hashlib.sha256(
        canonical_url.encode()
    ).hexdigest()


def load_seen():
    if STATE.exists():
        return set(
            json.loads(STATE.read_text())
        )
    return set()


def save_seen(seen):
    temporary = STATE.with_suffix(".tmp")

    temporary.write_text(
        json.dumps(sorted(seen), indent=2)
    )

    temporary.replace(STATE)


# ----------------------------------------
# Send Discord messages
# ----------------------------------------

def send_discord(message):

    webhook = os.environ.get(
        "DISCORD_WEBHOOK_URL"
    )

    if not webhook:
        raise RuntimeError(
            "Discord webhook secret is missing."
        )

    body = dict(message) if isinstance(message, dict) else {"content": message[:1900]}
    body["allowed_mentions"] = {"parse": []}
    parts = urlsplit(webhook)
    query = dict(parse_qsl(parts.query))
    query.update({"wait": "true", "with_components": "true"})
    destination = urlunsplit((parts.scheme, parts.netloc, parts.path, urlencode(query), ""))
    def build_request():
        return Request(destination, data=json.dumps(body).encode(),
                       headers={"Content-Type": "application/json", "User-Agent": "JujuBot/2.0"},
                       method="POST")

    for attempt in range(3):
        try:
            with urlopen(
                build_request(), timeout=20
            ) as response:
                return response.status

        except HTTPError as error:
            # Some webhook configurations reject link components. A rejected
            # 400 is safe to retry without the optional button; the embed link remains.
            if error.code == 400 and "components" in body and attempt < 2:
                body.pop("components")
                print("Retrying Discord embed without optional link button.")
                continue

            if error.code == 429 and attempt < 2:
                time.sleep(3)
                continue

            raise RuntimeError(
                f"Discord returned HTTP {error.code}"
            ) from None

        except (URLError, TimeoutError):
            raise RuntimeError(
                "Discord connection failed."
            ) from None


def format_message(job, match, preview=False):
    # Discord embeds cannot set fonts or background colors. Keep the typography
    # readable, using a blush accent, a small bow and native Markdown instead.
    posted = match.get("posted")
    today = False
    if posted:
        local_tz = ZoneInfo("America/Los_Angeles")
        today = posted.astimezone(local_tz).date() == datetime.now(local_tz).date()
        source = job.get("date_source", "Posted").lower()
        recency = ("today · " if today else "") + f"<t:{int(posted.timestamp())}:R>"
        date_line = f"{source}: {recency}"
    else:
        date_line = "posting date unverified"

    term = match.get("term", "confirm internship dates")
    grad_status = match.get("grad_status", "review")
    if grad_status == "year listed":
        eligibility = f"{CONFIG['graduation_year']} in stated window · verify exact requirements"
    else:
        eligibility = "check graduation eligibility"
        note = match.get("grad_note", "")
        if note and not note.startswith("No clear graduation"):
            eligibility += f" · {note[:100]}"
    if preview:
        eligibility = "sample card, not a live opportunity"

    description = (
        f"**{job['company'][:150]}** · { (job['location'] or 'location unlisted')[:200]}\n"
        f"*{date_line} · {term}*\n"
        f"♡ {eligibility}"
    )
    embed = {
        "title": job["title"][:256],
        "description": description,
        "url": job["url"],
        "color": 0xF2B8C9 if today else 0xC4A5AD,
    }
    return {
        "username": "JujuBot ୨୧",
        "embeds": [embed],
        "components": [{"type": 1, "components": [{"type": 2, "style": 5,
                       "label": "view preview ♡" if preview else "apply ♡", "url": job["url"]}]}],
    }


# ----------------------------------------
# Main scanner
# ----------------------------------------

def main():

    parser = argparse.ArgumentParser()

    parser.add_argument(
        "--test-webhook",
        action="store_true"
    )

    parser.add_argument(
        "--dry-run",
        action="store_true"
    )

    args = parser.parse_args()

    if args.test_webhook:
        sample = {"company": "Example employer", "title": "AI / Data Science Intern — design preview",
                  "location": "San Francisco, CA", "url": "https://github.com/jujuiu111/jujubot",
                  "date_source": "Example posted"}
        sample_match = {"terms": ["data science", "machine learning"], "term": "Summer 2027 (example)",
                        "grad_status": "review", "grad_note": "Example card; actual alerts will include source-reported dates.",
                        "notes": [], "posted": datetime.now(timezone.utc)}
        send_discord(format_message(sample, sample_match, preview=True))
        print("Preview embed sent.")
        return

    seen = load_seen()
    pending = {}
    failures = 0
    unknown_dates = 0
    stale_dates = 0

    for board in CONFIG["boards"]:

        company = board["company"]

        try:
            jobs = get_jobs(board)

            print(
                f"{company}: "
                f"{len(jobs)} jobs collected"
            )

        except Exception as error:

            failures += 1

            print(
                f"{company}: unable to fetch jobs "
                f"({type(error).__name__})"
            )

            continue

        for job in jobs:

            match = match_job(job)

            if not match:
                continue

            key = job_id(job)

            if key in seen or key in pending:
                continue
            status, posted = freshness(job)
            if status != "fresh":
                if status == "unknown":
                    unknown_dates += 1
                else:
                    stale_dates += 1
                print(f"Skipped ({status} date): {job['company']} — {job['title']}")
                continue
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
