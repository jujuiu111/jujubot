
import argparse
import hashlib
import html
import json
import os
import re
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from email.utils import parsedate_to_datetime
from collections import Counter

from datetime import datetime, timezone, timedelta
from zoneinfo import ZoneInfo
from pathlib import Path
from urllib.request import Request, urlopen
from urllib.parse import urlsplit, urlunsplit, parse_qsl, urlencode, quote
from urllib.error import HTTPError, URLError
import expansion as v8


ROOT = Path(__file__).resolve().parent
CONFIG = json.loads(
    (ROOT / "config.json").read_text()
)
STATE = ROOT / "seen_jobs.json"
HEALTH = ROOT / "board_health.json"


# ----------------------------------------
# Fetch public job board data
# ----------------------------------------

def fetch_json(url, payload=None):
    request = Request(
        url,
        data=json.dumps(payload).encode() if payload is not None else None,
        headers={
            "User-Agent": "JujuBot/1.0",
            "Accept": "application/json",
            "Content-Type": "application/json"
        }
    )

    with urlopen(request, timeout=12) as response:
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
    slug = quote(board["slug"], safe="")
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

    elif platform == "workday":
        jobs = get_workday_jobs(board)
    elif platform == "smartrecruiters":
        jobs = get_smartrecruiters_jobs(board)
    else:
        raise ValueError(f"Unsupported platform: {platform}")

    return [
        job for job in jobs
        if job["url"].startswith("https://")
    ]



def validate_board(board):
    platform=board["platform"]
    slug=quote(board["slug"],safe="")
    if platform=="ashby":
        data=fetch_json(f"https://api.ashbyhq.com/posting-api/job-board/{slug}")
        rows=data.get("jobs")
    elif platform=="greenhouse":
        data=fetch_json(f"https://boards-api.greenhouse.io/v1/boards/{slug}/jobs")
        rows=data.get("jobs")
    elif platform=="lever":
        rows=fetch_json(f"https://api.lever.co/v0/postings/{slug}?mode=json")
    elif platform=="smartrecruiters":
        data=fetch_json(f"https://api.smartrecruiters.com/v1/companies/{slug}/postings?limit=1")
        rows=data.get("content")
    elif platform=="workday":
        tenant=board["slug"]; site=board["site"]
        url=f"https://{tenant}.wd{int(board['wd'])}.myworkdayjobs.com/wday/cxs/{tenant}/{site}/jobs"
        data=workday_fetch(url,{"appliedFacets":{},"limit":1,"offset":0,"searchText":"intern"})
        rows=data.get("jobPostings")
    else:
        raise ValueError("Unsupported board")
    if not isinstance(rows,list):
        raise ValueError("Invalid board response")
    # Empty boards are valid: monitor them before an internship appears.
    return True


def get_smartrecruiters_jobs(board):
    """Public Posting API, releasedDate metadata, recent matching details only."""
    slug = quote(board["slug"], safe="")
    base = f"https://api.smartrecruiters.com/v1/companies/{slug}/postings"
    jobs, seen = [], set()
    for term in (("intern", "co-op", "インターン") if board.get("japan_focus") else ("intern", "co-op")):
        for page in range(int(CONFIG.get("smartrecruiters_max_pages", 3))):
            data = fetch_json(base + "?" + urlencode({"q":term,"limit":100,"offset":100*page,"destination":"PUBLIC"}))
            rows = data.get("content")
            if not isinstance(rows, list):
                raise ValueError("Unexpected SmartRecruiters response")
            for row in rows:
                jid = str(row.get("id") or "")
                if not jid or jid in seen:
                    continue
                seen.add(jid)
                loc = row.get("location") or {}
                location = ", ".join(str(loc[k]) for k in ("city","region","country") if loc.get(k))
                if loc.get("remote"):
                    location += "; Remote"
                job = {"company":board["company"], "title":row.get("name",""),
                       "location":location, "employment":(row.get("typeOfEmployment") or {}).get("label",""),
                       "posted_raw":row.get("releasedDate"),"date_source":"Released",
                       "url":f"https://jobs.smartrecruiters.com/{slug}/{quote(jid,safe='')}",
                       "description":""}
                if not match_job(job, precheck=True) or freshness(job)[0] == "stale":
                    continue
                try:
                    detail = fetch_json(base + "/" + quote(jid,safe=""))
                except HTTPError as e:
                    if e.code in (403,429):
                        raise
                    print(f"{board['company']}: SmartRecruiters detail skipped (HTTP {e.code})")
                    continue
                sections = ((detail.get("jobAd") or {}).get("sections") or {})
                job["description"] = clean_text(" ".join(str(v.get("text","")) for v in sections.values() if isinstance(v,dict)))
                if not job["description"]:
                    continue
                jobs.append(job)
            if len(rows) < 100 or (isinstance(data.get("totalFound"),int) and 100*(page+1)>=data["totalFound"]):
                break
            if page + 1 == int(CONFIG.get("smartrecruiters_max_pages",3)):
                print(f"{board['company']}: SmartRecruiters page cap; results may be incomplete.")
    return jobs


def workday_fetch(url, payload=None):
    time.sleep(float(CONFIG.get("workday_pause_seconds",1.5)))
    return fetch_json(url, payload)


def workday_days(label):
    """Workday gives calendar-day labels, not exact publication times."""
    label = (label or "").strip().lower()
    if label in ("posted today", "today"):
        return 0
    if label in ("posted yesterday", "yesterday"):
        return 1
    m = re.fullmatch(r"(?:posted )?(\d+)\+? days? ago", label)
    return int(m.group(1)) if m else None


def get_workday_jobs(board):
    tenant, site = board["slug"], board["site"]
    host = f"https://{tenant}.wd{int(board['wd'])}.myworkdayjobs.com"
    api = f"{host}/wday/cxs/{tenant}/{site}"
    jobs = []
    collected = set()
    max_days = int(CONFIG.get("catchup_max_age_days", 14))
    # Capture a single reference time. Relative dates are coarse: preserve
    # the reported day count and do not represent it as an exact timestamp.
    now = datetime.now(timezone.utc)
    pages = int(CONFIG.get("workday_max_pages", 5))
    for term in board.get("search_terms", ["intern", "co-op"]):
        for page in range(pages):
            data = workday_fetch(api + "/jobs", {"appliedFacets": {}, "limit": 20,
                              "offset": 20 * page, "searchText": term})
            entries = data.get("jobPostings")
            if not isinstance(entries, list):
                raise ValueError("Unexpected Workday response")
            for item in entries:
                path = item.get("externalPath", "")
                days = workday_days(item.get("postedOn"))
                if not path.startswith("/job/") or path in collected:
                    continue
                collected.add(path)
                if days is not None and days > max_days:
                    continue
                job = {"company": board["company"], "title": item.get("title", ""),
                       "location": item.get("locationsText") or "",
                       "description": "", "employment": "",
                       "url": f"{host}/en-US/{site}{path}",
                       "posted_raw": (now - timedelta(days=days)).isoformat() if days is not None else None,
                       "date_source": "Workday reported",
                       "posted_days": days}
                # Filter title before requesting detail; location may be
                # listed as "Multiple Locations" until detail is loaded.
                if not role_matches(job["title"]) and not secondary_title(job["title"]):
                    continue
                if not internship_title(job["title"]):
                    continue
                try:
                    info = workday_fetch(api + path).get("jobPostingInfo") or {}
                except (HTTPError, URLError, TimeoutError, ValueError) as error:
                    if isinstance(error, HTTPError) and error.code in (403, 429):
                        raise
                    print(f"{board['company']}: detail unavailable; skipped {job['title']}")
                    continue
                if not info.get("jobDescription"):
                    continue
                job["description"] = clean_text(info["jobDescription"])
                locations = [job["location"], info.get("location", "")]
                locations.extend(info.get("additionalLocations") or [])
                job["location"] = "; ".join(dict.fromkeys(str(x) for x in locations if x))
                job["employment"] = info.get("timeType") or ""
                jobs.append(job)
            if len(entries) < 20 or (isinstance(data.get("total"), int) and 20*(page+1) >= data["total"]):
                break
            if page == pages - 1:
                print(f"{board['company']}: Workday search {term!r} reached page cap ({pages}); results may be incomplete.")
    return jobs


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


def internship_title(text):
    return bool(re.search(r"\b(?:intern(?:ship)?s?|co[- ]?op)\b|インターン(?:シップ)?|就業体験",text,re.I))

def role_matches(text):
    return [term for term in CONFIG["role_terms"] if contains_term(text,term)] + [term for term in CONFIG.get("japan_role_terms",[]) if term in text]

SECONDARY_ROLE = re.compile(r"\b(?:technolog(?:y|ies)|tech|digital|business analytics|business intelligence|product(?: management| strategy)?|technical consulting|quantitative|strategy|research|innovation|engineering|software|computer science|information systems|information technology|operations|business analyst|systems|analytics|student researcher)\b|研究|技術|エンジニア|データ|企画", re.I)
TECHNICAL_ACTION = re.compile(
    r"\b(?:build(?:ing)?|develop(?:ing)?|implement(?:ing)?|train(?:ing)?|evaluat(?:e|ing|ion)|"
    r"analy[sz](?:e|ing)|analysis of|design(?:ing)?|creat(?:e|ing)|maintain(?:ing)?|"
    r"automat(?:e|ing)|model(?:ing|ling)?|optim(?:ize|ise|izing|ising)|work(?:ing)? with)\b"
    r".{0,110}\b(?:machine learning|deep learning|artificial intelligence|AI(?: models?| agents?| systems?)?|"
    r"large language models?|LLMs?|Python|SQL|data (?:pipelines?|models?|analytics|sets?|science|visuali[sz]ation)|"
    r"predictive models?|statistical models?|dashboards?|experiments?|computer vision|natural language processing|"
    r"recommend(?:ation|er) systems?|forecast(?:ing|s)?|ETL|ML models?|algorithms?)\b"
    r"|(?:機械学習|データ分析|データ基盤|生成AI|自然言語処理).{0,50}(?:開発|構築|分析|実装|研究)", re.I)

def secondary_title(title):
    # Unnamed university internships can also be relevant if responsibilities are explicit.
    return bool(SECONDARY_ROLE.search(title) or re.fullmatch(r"(?:summer\s+)?(?:20\d{2}\s+)?intern(?:ship)?(?:\s+20\d{2})?", title.strip(), re.I))

def description_match(description):
    return bool(TECHNICAL_ACTION.search(description or ""))

def japan_location(location):
    return location.strip().lower() == "jp" or any((term in location if any(ord(ch)>127 for ch in term) else contains_term(location,term)) for term in CONFIG.get("japan_locations",[]))

def japan_review(description):
    text=clean_text(description).replace("’","'")
    # Require affirmative English evidence, not just an English job title.
    language = re.search(r"\b(?:fluent(?:cy)? in|proficien(?:t|cy) in|business[- ]level|native[- ]level|strong|excellent|good|working language(?: is)?|working proficiency in|communicate in|conducted in)\s+(?:written and spoken |spoken and written )?English\b|\bEnglish\s+(?:language\s+)?(?:skills|proficiency|fluency|required|is required|is mandatory|speaking|communication|working environment|and Japanese)|\bEnglish\s*[:：]\s*(?:business|fluent|native|advanced|required|professional)|\b(?:work|working|communication)\s+(?:primarily\s+)?in English|\bEnglish[- ]speaking\b|英語(?:力|必須|でのコミュニケーション|での業務|で働|を使用|ができる|が必要|ビジネス)|ビジネスレベルの英語|英語で",text,re.I)
    if not language:
        # Explicit language-neutral work environment is useful, but absence of
        # a stated English requirement is not a confirmed language match.
        if re.search(r"\b(?:no Japanese (?:language )?(?:skills )?required|Japanese (?:language )?(?:is )?not required)\b|日本語(?:力)?不要",text,re.I):
            language_label="Japanese not required · verify English"
        else:
            return None
    else:
        language_label="English mentioned in qualifications · verify level"
    notes=[language_label]
    if re.search(r"\b(?:JLPT\s*N[12]|N[12]\s*(?:or above|level)|(?:native|business[- ]level|fluent)\s+(?:in\s+)?Japanese|Japanese\s+(?:fluency|required))\b|日本語(?:能力試験)?[ 　]*N[12]|ビジネスレベルの日本語|日本語必須",text,re.I):
        notes.append("Japanese proficiency check")
    if re.search(r"\b(?:must (?:currently )?(?:reside|live|be based) in Japan|already (?:living|based) in Japan|Japan[- ]based applicants only)\b|日本在住(?:者)?限定",text,re.I):
        notes.append("Japan residency requirement")
    if re.search(r"\b(?:no (?:visa )?sponsorship|without (?:visa )?sponsorship|(?:visa|work permit) sponsorship (?:is )?not (?:available|provided)|(?:must|already) (?:have|possess) (?:the )?(?:legal )?(?:right|authorization|authorisation) to work in Japan)\b|ビザ(?:の)?スポンサー(?:シップ)?なし|就労資格(?:必須|を有)",text,re.I):
        notes.append("existing work authorization stated · verify")
    else:
        notes.append("visa sponsorship not needed with Japanese passport")
    return notes

def match_job(job, rejections=None, precheck=False):
    def reject(reason):
        if rejections is not None:
            rejections[reason] += 1
        return None

    title = job["title"].lower().replace("’", "'")
    location = job["location"].lower()
    employment = job["employment"].lower()

    # Only internships and co-ops
    if not internship_title(title + " " + employment):
        return reject("not internship")

    # Primary title match, or a technical responsibility in a plausible secondary role.
    matched_terms = role_matches(title)
    secondary = False
    if not matched_terms or set(matched_terms) <= {"engineering intern", "エンジニア"}:
        if not secondary_title(title):
            return reject("role")
        if not precheck and not description_match(job["description"]):
            return reject("role: no technical responsibilities")
        matched_terms = role_matches(job["description"]) if not precheck else []
        matched_terms = matched_terms or ["technical responsibilities (review)"]
        secondary = True

    # Avoid explicitly off-season internships
    if "summer" not in title:
        if re.search(
            r"\b(winter|spring|fall|autumn)\b",
            title
        ):
            return reject("term")

    # Avoid summer internships for another year
    target_year = str(CONFIG["target_year"])

    explicit_year = re.search(
        r"\b(?:summer\s+20\d{2}|20\d{2}\s+summer)\b", title
    )

    if explicit_year and target_year not in explicit_year.group(0):
        return reject("term")
    term_year = re.search(r"\b(?:intern(?:ship)?|co[- ]?op)[ ,–—-]+(20\d{2})\b|\b(20\d{2})[ ,–—-]+(?:intern(?:ship)?|co[- ]?op)\b", title)
    is_japan = japan_location(location)
    if term_year and target_year not in term_year.groups() and not (is_japan and str(CONFIG["graduation_year"]) in term_year.groups()):
        return reject("term")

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
        "japan",
        "multiple locations",
        "various locations",
        "multiple",
    ]

    if not (
        location_match
        or is_japan
        or remote_match
        or unknown_location
    ):
        return reject("location")

    # A combined BS/MS/PhD position is not automatically graduate-only.
    undergrad = re.search(r"bachelor|undergrad|\bb\.?s\.?\b|\bb\.?a\.?\b", title, re.I)
    graduate = re.search(r"\b(?:ph\.?d\.?|doctoral|masters?|master's|mba|graduate student)\b", title, re.I)
    if graduate and not undergrad:
        return reject("degree")
    grad_status, grad_note = graduation_review(job["description"])
    if grad_status == "excluded":
        # A stated preference is not necessarily a mandatory requirement.
        if re.search(r"\b(?:preferred|ideally|preference)\b.{0,65}"+re.escape(grad_note),job["description"],re.I):
            grad_status,grad_note="review","Preferred graduation window; verify eligibility: "+grad_note
            secondary=True
        else:
            return reject("graduation")
    if graduate_only(job["description"]) or completed_degree_required(job["description"]):
        return reject("degree")
    if re.search(r"\b(?:for|must be|seeking|open to|looking for)\s+(?:current |undergraduate )?rising seniors?\b",job["description"],re.I) and not re.search(r"rising (?:sophomores?|juniors?)|sophomores?[,]?\s+(?:and|or)\s+juniors?",job["description"],re.I):
        return reject("class standing")

    notes = []
    japan_notes=[]
    # If a multi-location listing includes a supported US city, preserve the
    # US opportunity rather than requiring Japan-language evidence.
    us_location = any(contains_term(location,city) for city in CONFIG["locations"] if city.lower()!="tokyo")
    if is_japan and not us_location and not precheck:
        japan_notes=japan_review(job["description"])
        if japan_notes is None and CONFIG.get("japan_require_english_evidence",True):
            return reject("Japan: English evidence missing")
        japan_notes=japan_notes or ["English requirement unverified"]
        # Japanese graduation-cohort labels are not summer-year labels.
        cohort=re.search(r"(?:[(（]|\b)(20\d{2})[)）]?\s*(?:年卒|卒|entry level internship)",title,re.I)
        short_cohort=re.search(r"(?<!\d)(\d{2})卒",title)
        if (cohort and int(cohort.group(1))!=CONFIG["graduation_year"]) or (short_cohort and 2000+int(short_cohort.group(1))!=CONFIG["graduation_year"]):
            return reject("Japan graduation cohort")
        if re.search(r"\b(?:minimum|at least|for)\s+(?:6|six|12|twelve)\s*(?:months|month)\b|[６6１12]ヶ月以上",job["description"],re.I):
            japan_notes.append("long internship · check dates")
    if unknown_location:
        notes.append("Exact location needs review")

    summer = re.search(rf"\b(?:summer\s+{target_year}|{target_year}\s+summer)\b", title + " " + job["description"], re.I)
    term = f"Summer {target_year}" if summer else "Confirm internship dates"

    return {
        "terms": matched_terms,
        "secondary": secondary,
        "notes": notes,
        "grad_status": grad_status,
        "grad_note": grad_note,
        "term": term,
        "japan_notes": japan_notes,
    }


MONTHS = {"jan":1,"feb":2,"mar":3,"apr":4,"may":5,"jun":6,"jul":7,"aug":8,"sep":9,"oct":10,"nov":11,"dec":12,
          "spring":5,"summer":8,"fall":12,"autumn":12,"winter":12}
DATE_EXPR = r"(?:(Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|Jun(?:e)?|Jul(?:y)?|Aug(?:ust)?|Sep(?:tember)?|Oct(?:ober)?|Nov(?:ember)?|Dec(?:ember)?|Spring|Summer|Fall|Autumn|Winter)\.?\s+)?(20\d{2})"
GRAD_PREFIX = r"\b(?:graduat(?:ion(?:\s+date)?|ing|e)|class of)\b\s*:?\s*(?:date\s+)?(?:anytime\s+|any time\s+)?(?:is\s+|of\s+|in\s+|on\s+)?"

def month_value(label, year, end=False):
    if not label:
        return (int(year),12 if end else 1)
    key=label.lower()
    # For season-only boundaries use an inclusive month interval,
    # rather than assuming a specific institution's commencement day.
    if key in ("spring","summer","fall","autumn","winter"):
        ranges={"spring":(3,6),"summer":(6,9),"fall":(9,12),"autumn":(9,12),"winter":(1,3)}
        return (int(year),ranges[key][int(end)])
    return (int(year),MONTHS[key[:3]])

def graduation_review(description):
    text = clean_text(description).replace("’", "'")
    target=(int(CONFIG["graduation_year"]),int(CONFIG.get("graduation_month",5)))
    # Explicit March cutoff and Japanese labels (e.g. 2029年3月末までに卒業).
    cutoff=re.search(r"(?:expected graduation|graduation|graduate)\s+(?:date\s+)?(by|before|no later than)\s+(?:(the\s+end\s+of)\s+)?"+DATE_EXPR,text,re.I)
    if cutoff:
        op,end,m,y=cutoff.groups()
        allowed=target<month_value(m,y,False) if op.lower()=="before" and not end else target<=month_value(m,y,True)
        return ("year listed" if allowed else "excluded",cutoff.group(0))
    jp=re.search(r"(20\d{2})年\s*(\d{1,2})月(?:末)?までに卒業",text)
    if jp:
        allowed=target<=(int(jp[1]),int(jp[2]))
        return ("year listed" if allowed else "excluded",jp.group(0))
    # Match only graduation-linked date expressions, never unrelated years.
    span = re.search(GRAD_PREFIX+r"(?:(?:between|from)\s+)?"+DATE_EXPR+r"\s*(?:[-–—]|to|and|through)\s*"+DATE_EXPR,text,re.I)
    if span:
        a,y,b,z=span.groups()
        lo,hi=month_value(a,y),month_value(b,z,True)
        if lo<=hi:
            return ("year listed" if lo<=target<=hi else "excluded",span.group(0))
    bound = re.search(GRAD_PREFIX+r"(before|by|no later than|after|no earlier than|at least)\s+"+DATE_EXPR,text,re.I)
    if bound:
        op,m,y=bound.groups()
        cutoff=month_value(m,y,op in ("by","no later than","after"))
        if (op in ("by","no later than") and target>cutoff) or (op=="before" and target>=cutoff) or (op=="after" and target<=cutoff) or (op in ("no earlier than","at least") and target<cutoff):
            return "excluded",bound.group(0)
        return "year listed",bound.group(0)
    # "Graduating in Spring 2028 or later"; "December 2028 or earlier".
    suffix=re.search(GRAD_PREFIX+DATE_EXPR+r"\s+or\s+(later|earlier|after|before)",text,re.I)
    if suffix:
        m,y,op=suffix.groups()
        lo=month_value(m,y);hi=month_value(m,y,True)
        allowed=target>=lo if op in ("later","after") else target<=hi
        return ("year listed" if allowed else "excluded",suffix.group(0))
    # Multiple explicitly listed cohorts; don't treat these as ranges.
    cohorts=re.search(GRAD_PREFIX+DATE_EXPR+r"\s*(?:,\s*|\bor\s+)"+DATE_EXPR,text,re.I)
    if cohorts:
        a,y,b,z=cohorts.groups()
        allowed=any(month_value(m,v)<=target<=month_value(m,v,True) for m,v in ((a,y),(b,z)))
        return ("year listed" if allowed else "review",cohorts.group(0))
    # A single date is only exclusionary in clear eligibility language.
    single=re.search(r"\b(?:must (?:be )?graduat(?:e|ing)|(?:expected|anticipated) graduation(?: date)?|class of)\s*:?\s*(?:is |of |in |on )?"+DATE_EXPR,text,re.I)
    if single:
        m,y=single.groups()
        # Explicit alternatives and open-ended clauses must not be excluded.
        tail=text[single.end():single.end()+40]
        if not re.match(r"\s*(?:,|or|and|to|[-–—]|through)",tail,re.I):
            allowed=month_value(m,y)<=target<=month_value(m,y,True)
            return ("year listed" if allowed else "excluded",single.group(0))
    return "review","No clear graduation window found; check the original posting."

def graduate_only(description):
    text=clean_text(description).replace("’", "'")
    text=re.sub(r"\bph\.?\s*d\.?\b","PhD",text,flags=re.I)
    # Exclude only a required advanced-degree program, not optional skills,
    # degree alternatives, supervisors' credentials, or preferred qualifications.
    for m in re.finditer(r"\b(?:must be|must currently be|required to be|currently)\s+(?:currently\s+)?(?:enrolled (?:in|as)|pursuing|working towards?)\s+([^.;]{1,120})",text,re.I):
        clause=m.group(1)
        if re.search(r"\b(?:master'?s|masters|ph\.?d\.?|doctoral|mba)\b",clause,re.I) and not re.search(r"bachelor|undergrad|\bbs\b|\bba\b|or equivalent",clause,re.I):
            if re.search(r"\b(?:preferred|a plus|ideally)\b",clause,re.I):
                continue
            return True
    return False

def completed_degree_required(description):
    text=clean_text(description).replace("’","'")
    if re.search(r"\b(?:currently (?:pursuing|enrolled)|pursuing a|working toward|working towards)\b[^.;]{0,100}\b(?:bachelor|undergrad)",text,re.I):
        return False
    if re.search(r"\b(?:must (?:have|hold)|(?:a )?completed|earned)\s+(?:a\s+)?bachelor(?:'s)?\s+degree",text,re.I):
        return True
    return bool(re.search(r"\b(?:required|minimum|basic) qualifications\s*:?\s*(?:[-*•]\s*)?(?:a\s+)?bachelor(?:'s)?\s+degree\b",text,re.I))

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
    days = job.get("posted_days")
    if days is not None:
        if days < 0: return "unknown", None
        posted = now - timedelta(days=days)
    if posted is None and job.get("detail_url"):
        try:
            posted = parse_posted(fetch_json(job["detail_url"]).get("first_published"))
        except (HTTPError, URLError, TimeoutError, ValueError, KeyError):
            posted = None
    if posted is None or posted > now + timedelta(minutes=5):
        return "unknown", None
    age = now - posted
    if age <= timedelta(days=int(CONFIG.get("max_post_age_days",7))):
        return "fresh", posted
    if age <= timedelta(days=int(CONFIG.get("catchup_max_age_days",14))):
        return "catchup", posted
    return "stale", posted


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

def send_discord(message, channel=None):

    webhook = (os.environ.get(f"DISCORD_{channel}_WEBHOOK_URL") if channel else None) or os.environ.get("DISCORD_WEBHOOK_URL")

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
                result = json.load(response) if response.status == 200 else {}
                if not result.get("id") or not result.get("channel_id"):
                    raise RuntimeError("Discord did not return a message ID; delivery could not be confirmed.")
                print(f"Discord confirmed HTTP {response.status}; channel ID {result['channel_id']}; message ID {result['id']}")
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
        if job.get("posted_days") is not None:
            days = job["posted_days"]
            today = days == 0
            recency = "today" if days == 0 else ("yesterday" if days == 1 else f"{days} days ago")
        date_line = f"{source}: {recency}"
    else:
        first = parse_posted(match.get("first_observed"))
        date_line = ("first spotted by JujuBot <t:"+str(int(first.timestamp()))+":R> · publication date unverified") if first else "publication date unverified"

    if match.get("secondary"):
        date_line += " · technical responsibilities match"
    if match.get("tier")=="catchup":
        date_line += " · catch-up"
    term = match.get("term", "confirm internship dates")
    grad_status = match.get("grad_status", "review")
    if grad_status == "year listed":
        eligibility = f"May {CONFIG['graduation_year']} in stated window · verify other requirements"
    else:
        eligibility = "check graduation eligibility"
        note = match.get("grad_note", "")
        if note and not note.startswith("No clear graduation"):
            eligibility += f" · {note[:100]}"
    if match.get("notes") and not preview:
        eligibility += " · " + " · ".join(match["notes"])[:140]
    if preview:
        eligibility = "sample card, not a live opportunity"

    description = (
        f"**{job['company'][:150]}** · { (job['location'] or 'location unlisted')[:200]}\n"
        f"*{date_line} · {term}*\n"
        f"♡ {eligibility}" + (f" · {match['score']}/100" if "score" in match else "") + ("\n🇯🇵 " + " · ".join(match.get("japan_notes",[])) if match.get("japan_notes") and not preview else "")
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


def status_message(info):
    if not info:
        return {"username":"JujuBot ୨୧","embeds":[{"title":"୨୧ scanner status","description":"No saved scan yet. Run dry-run or alerts first.","color":0xF2B8C9}]}
    completed=parse_posted(info.get("completed"))
    stamp=f"<t:{int(completed.timestamp())}:R>" if completed else "unknown"
    cooldown=info.get("workday_retry_after")
    desc=(f"Last scan: {stamp} · {info['mode']}\n"
          f"**{info['responding']}/{info['attempted']}** boards responded · {info['configured']} configured\n"
          f"{info['failures']} failed · {info['deferred']} deferred\n"
          f"**{info['matches']}** new matches · **{info['sent']}** alerts delivered")
    if cooldown and parse_posted(cooldown) and parse_posted(cooldown)>datetime.now(timezone.utc):
        desc+=f"\nWorkday cooling down until <t:{int(parse_posted(cooldown).timestamp())}:t>."
    if info.get("collected") is not None:
        desc+=f"\n{info['collected']:,} listings · {info.get('primary',0)} primary · {info.get('secondary',0)} secondary · {info.get('catchup',0)} catch-up"
    if info.get("gap_minutes",0)>45:
        desc+=f"\n⚠ previous successful scan gap: {info['gap_minutes']} min"
    if info.get("discovered") is not None:
        desc+=f"\n{info['discovered']} discovered boards · {info.get('review',0)} unverified-date matches"
    if completed and datetime.now(timezone.utc)-completed>timedelta(minutes=45):
        desc+="\n⚠ scan overdue (>45 min)"
    return {"username":"JujuBot ୨୧","embeds":[{"title":"୨୧ scanner check-in","description":desc,"color":0xF2B8C9}]}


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

    parser.add_argument("--status-webhook",action="store_true")
    parser.add_argument("--scheduled",action="store_true",help="Apply board cadence for external scheduler")
    parser.add_argument("--discover",action="store_true")
    parser.add_argument("--discover-dry-run",action="store_true")
    args = parser.parse_args()
    if args.discover or args.discover_dry_run:
        if args.discover_dry_run:
            import tempfile
            with tempfile.TemporaryDirectory() as temp:
                import shutil
                path=Path(temp)/"discovered_boards.json"
                if v8.DISCOVERY.exists(): shutil.copyfile(v8.DISCOVERY,path)
                v8.run_discovery(CONFIG,validate_board,path=path)
        else:
            v8.run_discovery(CONFIG,validate_board)
        return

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
    try:
        health = json.loads(HEALTH.read_text()) if HEALTH.exists() else {}
    except (ValueError,OSError):
        health = {}
    if args.status_webhook:
        send_discord(status_message(health.get("last_scan")), "HEALTH")
        print("Status card sent.")
        return
    now = datetime.now(timezone.utc)
    scheduled = args.scheduled or os.environ.get("GITHUB_EVENT_NAME") == "schedule"
    previous_success=parse_posted(health.get("last_successful_scan"))
    gap_minutes=int((now-previous_success).total_seconds()/60) if previous_success else 0
    day=now.astimezone(ZoneInfo("America/Los_Angeles")).date().isoformat()
    # Per-job first observation for unknown publication dates; do not label as freshly posted.
    observed=health.setdefault("first_observed",{})
    cutoff=now-timedelta(days=30)
    observed={k:v for k,v in observed.items() if parse_posted(v) and parse_posted(v)>=cutoff}
    health["first_observed"]=observed
    def save_health():
        temp=HEALTH.with_suffix(".tmp")
        temp.write_text(json.dumps(health,indent=2)+"\n")
        temp.replace(HEALTH)
    def cooldown(board,error):
        limited_at=datetime.now(timezone.utc)
        default=limited_at+timedelta(minutes=int(CONFIG.get("workday_default_cooldown_minutes",60)))
        raw=error.headers.get("Retry-After") if error.headers else None
        try:
            reset=limited_at+timedelta(seconds=int(raw)) if raw and raw.isdigit() else parsedate_to_datetime(raw)
            if reset and reset.tzinfo:
                default=max(default,reset)
        except (ValueError,TypeError,OverflowError):
            pass
        state=health["boards"][v8.board_key(board)]
        state["retry_after"]=max(default,parse_posted(state.get("retry_after")) or default).isoformat()
        # Stop the Workday loop immediately. If explicit server guidance or repeated
        # cross-tenant 429s indicate a broader limit, retain platform-wide cooldown.
        recent={k:v for k,v in health.get("workday_limits",{}).items()
                if parse_posted(v) and limited_at-parse_posted(v)<timedelta(hours=6)}
        recent[board["slug"].lower()]=limited_at.isoformat()
        health["workday_limits"]=recent
        if raw or len(recent)>=2:
            health["workday_retry_after"]=default.isoformat()
        if not args.dry_run: save_health()
        print(f"Workday rate limited at {board['company']}; tenant paused until {state['retry_after']}; stopping Workday for this scan.")
    pending = {}
    failures = 0
    unknown_dates = 0
    stale_dates = 0

    def scan_board(board):
        jobs = get_jobs(board)
        collected = {}
        counts = Counter({"unknown": 0, "stale": 0, "seen": 0, "filtered": 0})
        reasons=Counter()
        examples={}
        for job in jobs:
            reason=Counter()
            match = match_job(job,reason)
            reasons.update(reason)
            if not match:
                for label in reason:
                    if label!="not internship" and len(examples.setdefault(label,[]))<2:
                        examples[label].append(f"{job['company']} | {job['title']} | {job['location']}")
                counts["filtered"] += 1
                continue
            key = job_id(job)
            aliases=v8.alias_keys(job)
            if key in seen or aliases.intersection(seen) or key in collected:
                counts["seen"] += 1
                continue
            status, posted = freshness(job)
            if status != "fresh":
                counts[status] += 1
            if status == "stale":
                continue
            if status == "catchup" and (match.get("secondary") or match.get("notes")):
                continue
            match["tier"]=status
            match["review"]=status=="unknown" or match.get("secondary",False)
            match["posted"] = posted
            match["aliases"]=aliases
            match["priority"] = board.get("priority", 1)
            collected[key] = (job, match)
        return len(jobs), collected, counts, reasons, examples

    total_jobs = already_seen = filtered = 0
    all_boards=v8.all_boards(CONFIG)
    regular,workday=v8.select_boards(all_boards,health,now,CONFIG,force=not scheduled)
    reasons=Counter()
    results=Counter()
    near_misses={}
    attempts=0
    deferred=len(all_boards)-len(regular)-len(workday)
    pending_aliases=set()
    def record(board,result=None,error=None):
        nonlocal total_jobs,filtered,already_seen,unknown_dates,stale_dates,failures,attempts
        attempts+=1
        platform=board["platform"]
        v8.record_board(health,board,datetime.now(timezone.utc),error)
        if error:
            failures+=1
            results[platform+" failed"]+=1
            reason=f"HTTP {error.code}" if isinstance(error,HTTPError) else type(error).__name__
            print(f"{board['company']}: unable to fetch jobs ({reason})")
            return
        count,matches,counts,rejected,examples=result
        results[platform+" ok"]+=1
        total_jobs+=count
        filtered+=counts["filtered"]
        already_seen+=counts["seen"]
        unknown_dates+=counts["unknown"]
        stale_dates+=counts["stale"]
        reasons.update(rejected)
        for reason,rows in examples.items():
            near_misses.setdefault(reason,[]).extend(rows[:max(0,3-len(near_misses.get(reason,[])))])
        for key,pair in matches.items():
            aliases=pair[1].get("aliases",set())
            if pair[1].get("tier")=="unknown":
                pair[1]["first_observed"]=observed.setdefault(key,now.isoformat())
                # An old undated candidate is not new merely because it was never delivered.
                if now-parse_posted(pair[1]["first_observed"])>timedelta(days=7):
                    continue
            if key not in pending and not aliases.intersection(pending_aliases):
                pending[key]=pair
                pending_aliases.update(aliases)
        print(f"{board['company']}: {count} jobs, {len(matches)} unseen candidates")
    with ThreadPoolExecutor(max_workers=min(12,max(1,int(CONFIG.get("max_workers",8))))) as pool:
        futures={pool.submit(scan_board,b):b for b in regular}
        for future in as_completed(futures):
            board=futures[future]
            try:
                record(board,future.result())
            except Exception as error:
                record(board,error=error)
    if not args.dry_run:
        save_health()
    # Workday is intentionally serial and separately scheduled. A rate limit
    # pauses the entire Workday group, rather than retrying other tenants.
    retry_after=max(filter(None,[parse_posted(health.get("workday_retry_after")),parse_posted(v8.read_json(v8.DISCOVERY,{}).get("workday_retry_after"))]),default=None)
    if retry_after and retry_after>now:
        health["workday_retry_after"]=retry_after.isoformat()
        deferred+=len(workday)
        print(f"Workday cooling down until {retry_after.isoformat()}; {len(workday)} boards deferred.")
    else:
        for index,board in enumerate(workday):
            try:
                record(board,scan_board(board))
            except Exception as error:
                record(board,error=error)
                if isinstance(error,HTTPError) and error.code==429:
                    cooldown(board,error)
                    deferred+=len(workday)-index-1
                    break
    snapshot={"completed":datetime.now(timezone.utc).isoformat(),"mode":"dry-run" if args.dry_run else "alerts",
                         "responding":attempts-failures,"attempted":attempts,"configured":len(all_boards),
                         "failures":failures,"deferred":deferred,"matches":len(pending),"sent":0,
                         "workday_retry_after":health.get("workday_retry_after"),
                         "discovered":len(all_boards)-len(CONFIG["boards"]),
                         "review":sum(m.get("tier")=="unknown" for _,m in pending.values()),
                         "collected":total_jobs,"gap_minutes":gap_minutes,
                         "primary":sum(m.get("tier")=="fresh" and not m.get("secondary") for _,m in pending.values()),
                         "secondary":sum(bool(m.get("secondary")) for _,m in pending.values()),
                         "catchup":sum(m.get("tier")=="catchup" for _,m in pending.values()),
                         "already_seen":already_seen,"stale":stale_dates,"unknown":unknown_dates,
                         "source_results":dict(results),"rejection_reasons":dict(reasons)}
    if not args.dry_run:
        health["last_scan"]=snapshot
        if attempts>failures: health["last_successful_scan"]=snapshot["completed"]
        save_health()
    if attempts and failures==attempts:
        raise RuntimeError("All attempted job boards failed.")
    print(f"Boards responding: {attempts-failures}/{attempts} attempted; {len(all_boards)} configured; {deferred} deferred; {total_jobs} collected; {failures} failures.")
    print("Source results:",dict(results))
    print("Rejection reasons:",dict(reasons))
    print("Near-miss samples (not eligible alerts):",json.dumps(near_misses,ensure_ascii=False))
    print(f"Role/location/eligibility filtered: {filtered}; already sent: {already_seen}.")
    print(f"Freshness: {stale_dates} older than catch-up window; {unknown_dates} undated candidates; {snapshot['catchup']} catch-up candidates.")
    print(f"Alert candidates: {snapshot['primary']} primary, {snapshot['secondary']} secondary, {snapshot['review']} undated, {snapshot['catchup']} catch-up.")
    print(f"Found {sum(m.get('tier')=='fresh' for _,m in pending.values())} unseen matching internships within {CONFIG.get('max_post_age_days',7)} days.")
    for job,match in pending.values():
        match["score"]=v8.score(job,match,CONFIG,now)
    def rank(item):
        job,match=item[1]
        tier=match.get("tier")
        posted=match.get("posted")
        priority=4 if tier=="fresh" and not match.get("secondary") and posted and now-posted<=timedelta(days=1) else (3 if tier=="fresh" and not match.get("secondary") else (2 if tier=="fresh" else (1 if tier=="unknown" else 0)))
        return (priority,match["score"],posted or datetime.min.replace(tzinfo=timezone.utc))
    pending = dict(sorted(pending.items(), key=rank, reverse=True))
    if not pending:
        print("No new qualifying jobs. No Discord alert was sent. Use test mode to check delivery.")

    if args.dry_run:
        print("DRY RUN: no Discord messages will be sent.")

        for job, match in pending.values():
            print(json.dumps(format_message(job, match), ensure_ascii=False, indent=2))
            print("-" * 40)

        return

    limit = CONFIG["max_alerts_per_run"]
    immediate=[(k,p) for k,p in pending.items() if p[1].get("tier")!="catchup"]
    # Bound secondary/undated review alerts separately so they cannot crowd out primary.
    primary=[(k,p) for k,p in immediate if not p[1].get("review")]
    reviews=[(k,p) for k,p in immediate if p[1].get("review")]
    selected=primary[:limit]+reviews[:min(max(0,limit-len(primary)),int(CONFIG.get("max_review_alerts_per_run",5)))]
    def mark_delivered(key,match):
        seen.add(key)
        seen.update(match.get("aliases",set()))
        save_seen(seen)
        health["first_observed"].pop(key,None)
        health["last_scan"]["sent"]+=1
        save_health()
    for key,(job,match) in selected:
        send_discord(format_message(job,match),v8.category(job,match))
        mark_delivered(key,match)
        print(f"Alert sent: {job['title']} at {job['company']}")
        time.sleep(0.6)
    # One bounded daily catch-up digest, only strong, known-date matches.
    catchups=[(k,p) for k,p in pending.items() if p[1].get("tier")=="catchup"]
    if catchups and health.get("last_catchup_digest")!=day:
        batch=catchups[:int(CONFIG.get("max_catchup_per_day",8))]
        embeds=[format_message(job,match)["embeds"][0] for _,(job,match) in batch]
        send_discord({"username":"JujuBot ୨୧","content":"୨୧ catch-up · active postings from 8–14 days ago","embeds":embeds},"REVIEW")
        for key,(_,match) in batch:
            mark_delivered(key,match)
        health["last_catchup_digest"]=day
        save_health()
    if gap_minutes>45 and attempts>failures and health.get("last_gap_report")!=day:
        send_discord(status_message(health["last_scan"]),"HEALTH")
        health["last_gap_report"]=day
        health["last_daily_report"]=day
        save_health()
    if scheduled and CONFIG.get("daily_health_report",True):
        day=datetime.now(ZoneInfo("America/Los_Angeles")).date().isoformat()
        if health.get("last_daily_report")!=day:
            send_discord(status_message(health["last_scan"]), "HEALTH")
            health["last_daily_report"]=day
            save_health()
            print("Daily status card delivered.")


if __name__ == "__main__":
    main()


