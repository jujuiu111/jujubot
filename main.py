
import argparse
import hashlib
import html
import json
import os
import re
import time

from pathlib import Path
from urllib.request import Request, urlopen
from urllib.parse import urlsplit, urlunsplit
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
                "employment": ""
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
                )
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
                )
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

    # Flag graduation requirements for manual review
    notes = []

    if unknown_location:
        notes.append("Location needs review")

    if "summer" not in title:
        notes.append("Internship dates need review")

    graduation = re.search(
        r".{0,40}\b"
        r"(?:graduation|graduating|graduate|class of)"
        r"\b.{0,100}",
        job["description"],
        re.IGNORECASE
    )

    if graduation:
        notes.append(
            "Check graduation eligibility: "
            + graduation.group(0).strip()
        )
    else:
        notes.append(
            "Graduation eligibility not verified"
        )

    if re.search(
        r"\b(phd|doctoral|mba|master)\b",
        title
    ):
        notes.append("Degree requirements need review")

    return {
        "terms": matched_terms,
        "notes": notes
    }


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

    payload = json.dumps({
        "content": message[:1900],
        "allowed_mentions": {
            "parse": []
        }
    }).encode()

    request = Request(
        webhook,
        data=payload,
        headers={
            "Content-Type": "application/json",
            "User-Agent": "JujuBot/1.0"
        },
        method="POST"
    )

    for attempt in range(3):
        try:
            with urlopen(
                request, timeout=20
            ) as response:
                return response.status

        except HTTPError as error:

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


def format_message(job, match):

    keywords = ", ".join(match["terms"])

    notes = "\n".join(
        f"• {note}"
        for note in match["notes"]
    )

    return (
        f"🚨 **JUJUBOT INTERNSHIP ALERT**\n\n"
        f"**{job['title']}**\n"
        f"🏢 {job['company']}\n"
        f"📍 {job['location'] or 'Not listed'}\n"
        f"🎯 Matched: {keywords}\n\n"
        f"**Things to verify:**\n"
        f"{notes}\n\n"
        f"🔗 <{job['url']}>"
    )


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
        send_discord(
            "💌 JujuBot is officially working!"
        )
        return

    seen = load_seen()
    pending = {}
    failures = 0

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

            if key not in seen:
                pending[key] = (job, match)

    if failures == len(CONFIG["boards"]):
        raise RuntimeError(
            "All job boards failed."
        )

    print(
        f"Found {len(pending)} "
        f"new matching internships"
    )

    if args.dry_run:

        for job, match in pending.values():
            print(format_message(job, match))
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
