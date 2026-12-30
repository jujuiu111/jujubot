"""Public discovery, identity, ranking and scheduling helpers (stdlib only)."""
import hashlib
import html
import json
import re
import ipaddress
import socket
import time
import urllib.robotparser
from datetime import datetime, timedelta, timezone
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import urlsplit, unquote, urlunsplit, parse_qsl, urlencode, urljoin
from urllib.request import Request, urlopen, build_opener, HTTPRedirectHandler
from urllib.error import HTTPError

ROOT = Path(__file__).resolve().parent
DISCOVERY = ROOT / "discovered_boards.json"
RAW = "https://raw.githubusercontent.com/"
SOURCES = [
    ("Simplify / Pitt CSC", RAW+"SimplifyJobs/Summer2027-Internships/dev/README.md"),
    ("Community 2027", RAW+"austinLorenzMccoy/summer2027-internships/dev/README.md"),
    ("Early Career Radar", RAW+"jujuiu111/early-career-radar/main/data/state.json"),
    ("YC directory", "https://www.ycombinator.com/companies"),
    ("a16z portfolio", "https://portfoliojobs.a16z.com/jobs"),
    ("Sequoia companies", "https://www.sequoiacap.com/companies/"),
]
MAX_BYTES = 8_000_000

def utcnow():
    return datetime.now(timezone.utc)

def read_json(path, default):
    try:
        return json.loads(path.read_text())
    except (OSError, ValueError):
        return default

def atomic_json(path, data):
    temp = path.with_suffix(".tmp")
    temp.write_text(json.dumps(data, ensure_ascii=False, indent=2)+"\n")
    temp.replace(path)

def board_key(b):
    key = b["platform"]+":"+b["slug"].lower()
    if b["platform"] == "workday":
        key += ":"+str(b["wd"])+":"+b["site"].lower()
    return key

def board_interval(b, cfg):
    if b["platform"] == "workday":
        return max(int(cfg.get("workday_interval_minutes", 180)), int(b.get("scan_every_minutes", 60)))
    default = 15 if b.get("priority",1)>=3 else (30 if b.get("priority",1)==2 else 60)
    return max(15, int(b.get("scan_every_minutes", default)))

def select_boards(boards, health, now, cfg, force=False):
    states = health.get("boards", {})
    def state(b):
        return states.get(board_key(b), {})
    def stamp(value):
        try:
            return datetime.fromisoformat(value).timestamp()
        except (ValueError, TypeError, AttributeError):
            return 0
    def due(b):
        s = state(b)
        if stamp(s.get("retry_after")) > now.timestamp():
            return False
        return force or now.timestamp()-stamp(s.get("last_success")) >= 60*board_interval(b,cfg)
    # Never repeat the first tenant after a failure while others wait.
    eligible = sorted((b for b in boards if due(b)), key=lambda b: (
        stamp(state(b).get("last_attempt")), -int(b.get("priority",1)), board_key(b)))
    regular = [b for b in eligible if b["platform"]!="workday"]
    workday = [b for b in eligible if b["platform"]=="workday"]
    return regular[:int(cfg.get("max_regular_boards_per_run", 700))], workday[:int(cfg.get("max_workday_boards_per_run", 4))]

def record_board(health, b, now, error=None):
    s = health.setdefault("boards", {}).setdefault(board_key(b), {})
    s["last_attempt"] = now.isoformat()
    if error is None:
        s.update(last_success=now.isoformat(), failures=0, retry_after=None, error=None)
    else:
        count = int(s.get("failures",0))+1
        delay = min(24*60, 15*2**min(count,6))
        if isinstance(error, HTTPError):
            if error.code in (403,404,410):
                delay = max(delay, 24*60)
            if error.headers:
                value = error.headers.get("Retry-After","")
                if value.isdigit():
                    delay = max(delay, int(value)/60)
                else:
                    try:
                        from email.utils import parsedate_to_datetime
                        delay = max(delay,(parsedate_to_datetime(value)-now).total_seconds()/60)
                    except (ValueError,TypeError,OverflowError):
                        pass
        s.update(failures=count, retry_after=(now+timedelta(minutes=delay)).isoformat(),
                 error=("HTTP "+str(error.code) if isinstance(error,HTTPError) else type(error).__name__))

def norm_token(value):
    return re.sub(r"[^A-Za-z0-9_.-]", "", value)

def board_from_link(url, company=""):
    """Only known ATS origins and valid literal board routes; no arbitrary fetch."""
    try:
        p=urlsplit(html.unescape(url)); host=(p.hostname or "").lower(); port=p.port
    except ValueError:
        return None
    if p.scheme!="https" or p.username or p.password or port not in (None,443):
        return None
    parts=[unquote(x) for x in p.path.split("/") if x]
    platform=slug=None
    extra={}
    if host in ("boards.greenhouse.io","job-boards.greenhouse.io","boards-api.greenhouse.io"):
        if host=="boards-api.greenhouse.io" and parts[:2]==["v1","boards"]: parts=parts[2:]
        if parts: platform,slug="greenhouse",parts[0]
    elif host in ("jobs.ashbyhq.com","api.ashbyhq.com"):
        if host=="api.ashbyhq.com" and parts[:2]==["posting-api","job-board"]: parts=parts[2:]
        if parts: platform,slug="ashby",parts[0]
    elif host in ("jobs.lever.co","api.lever.co"):
        if host=="api.lever.co" and parts[:2]==["v0","postings"]: parts=parts[2:]
        if parts: platform,slug="lever",parts[0]
    elif host=="jobs.smartrecruiters.com" and parts:
        platform,slug="smartrecruiters",parts[0]
    else:
        m=re.fullmatch(r"([a-z0-9-]+)\.wd(\d{1,2})\.myworkdayjobs\.com",host)
        if m and parts:
            if re.fullmatch(r"[a-z]{2}-[A-Z]{2}",parts[0]): parts=parts[1:]
            if parts and parts[0] not in ("job","wday","en-US"):
                platform,slug="workday",m[1]
                extra={"wd":int(m[2]),"site":parts[0]}
    if not slug or norm_token(slug)!=slug or any(isinstance(v,str) and norm_token(v)!=v for v in extra.values()):
        return None
    if slug.lower() in ("embed","api","jobs","postings","careers","job"):
        return None
    return {"company": (company.strip() or slug)[:120], "platform":platform, "slug":slug, **extra,
            "priority":2 if platform!="workday" else 1,
            "scan_every_minutes":60 if platform=="workday" else 30}

def fetch_text(url):
    with urlopen(Request(url,headers={"User-Agent":"JujuBot/8 (public career discovery)","Accept":"*/*"}),timeout=20) as r:
        data=r.read(MAX_BYTES+1)
        if len(data)>MAX_BYTES: raise ValueError("Source too large")
        return data.decode("utf-8","replace")

class Rows(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True); self.rows=[]; self.row=None; self.cell=None
    def handle_starttag(self, tag, attrs):
        if tag=="tr": self.row=[]
        if tag in ("td","th") and self.row is not None: self.cell={"text":"","links":[]}
        if tag=="a" and self.cell is not None:
            url=dict(attrs).get("href")
            if url: self.cell["links"].append(url)
        if tag=="br" and self.cell is not None: self.cell["text"]+=" "
    def handle_data(self,data):
        if self.cell is not None: self.cell["text"]+=data
    def handle_endtag(self,tag):
        if tag in ("td","th") and self.cell is not None and self.row is not None:
            self.row.append(self.cell); self.cell=None
        if tag=="tr" and self.row is not None:
            self.rows.append(self.row); self.row=None

def extract_rows(body):
    parser=Rows(); parser.feed(body)
    rows=parser.rows
    # Some community lists use Markdown tables instead of HTML.
    for line in body.splitlines():
        if line.startswith("|") and line.count("|")>=5:
            cells=line.strip("|").split("|")
            rows.append([{"text":re.sub(r"\[([^\]]+)\]\([^)]+\)",r"\1",c).strip(" *"),"links":re.findall(r"https://[^)\s|<>]+",c)} for c in cells])
    previous=""
    for row in rows:
        if len(row)<4: continue
        name,title,loc=(x["text"].strip() for x in row[:3])
        if name in ("↳",""): name=previous
        if not name or name.lower()=="company" or not title: continue
        previous=name
        if "🔒" in "".join(c["text"] for c in row): continue
        links=[u for c in row[3:] for u in c["links"] if u.startswith("https://")]
        # Prefer the employer's link, not a tracking/redirect site.
        for url in links:
            if board_from_link(url,name):
                yield name,title,loc,url
                break

def collect_candidates(name, body):
    if name=="Early Career Radar":
        data=json.loads(body)
        for b in data.get("boards",{}).values():
            kind=b.get("kind")
            if kind not in ("ashby","lever","greenhouse","smartrecruiters"): continue
            slug=b.get("slug","")
            if slug and norm_token(slug)==slug:
                yield {"company":str(b.get("company",slug))[:120],"platform":kind,"slug":slug,"priority":3,"scan_every_minutes":30}
        return
    if name in ("Simplify / Pitt CSC","Community 2027"):
        for company,_,_,url in extract_rows(body):
            b=board_from_link(url,company)
            if b: yield b
        return
    # Portfolio pages: accept explicit ATS links only; not speculative slugs.
    for url in re.findall(r'https://[^\s"<>\\]+',body):
        b=board_from_link(url)
        if b: yield b

class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None

def public_origin(url):
    """Reject private/local/literal hosts and redirect-based network pivots."""
    p=urlsplit(url); host=p.hostname or ""
    if p.scheme!="https" or p.username or p.password or p.port not in (None,443) or "." not in host:
        raise ValueError("Not a public HTTPS website")
    if not re.fullmatch(r"[a-zA-Z0-9.-]+",host) or host.endswith((".local",".internal",".localhost")):
        raise ValueError("Invalid public website host")
    try:
        ipaddress.ip_address(host)
    except ValueError:
        pass
    else:
        raise ValueError("Literal IP not allowed")
    for info in socket.getaddrinfo(host,443,type=socket.SOCK_STREAM):
        if not ipaddress.ip_address(info[4][0]).is_global:
            raise ValueError("Non-public DNS result")
    return "https://"+host.lower()

def bounded_public_html(url):
    public_origin(url)
    req=Request(url,headers={"User-Agent":"JujuBot/8","Accept":"text/html,text/plain"})
    with build_opener(NoRedirect()).open(req,timeout=8) as res:
        body=res.read(750_001)
        if len(body)>750_000: raise ValueError("Page too large")
        return body.decode("utf-8","replace")

class Links(HTMLParser):
    def __init__(self):
        super().__init__();self.links=[]
    def handle_starttag(self,tag,attrs):
        if tag=="a":
            href=dict(attrs).get("href")
            if href: self.links.append(href)

def website_boards(site, company):
    # Only a small number of public official-site pages, only if robots permits.
    origin=public_origin(site)
    robots=urllib.robotparser.RobotFileParser()
    try:
        robots.parse(bounded_public_html(origin+"/robots.txt").splitlines())
    except HTTPError as e:
        if e.code!=404: return []
        robots.parse([])
    except (OSError,ValueError):
        return []
    pages=[site]; result={}
    for page in pages:
        if len(pages)>3: del pages[3:]
        if not robots.can_fetch("JujuBot",page): continue
        delay=robots.crawl_delay("JujuBot") or 0
        if delay>10: continue
        time.sleep(max(1,delay))
        try:
            parser=Links();parser.feed(bounded_public_html(page))
        except (OSError,ValueError): continue
        for href in parser.links:
            url=urljoin(page,href)
            b=board_from_link(url,company)
            if b: result[board_key(b)]=b
            elif len(pages)<3 and url.startswith(origin+"/") and re.search(r"/(?:careers?|jobs|join-us)(?:/|$)",urlsplit(url).path,re.I) and url not in pages:
                pages.append(url)
    return list(result.values())

def run_discovery(cfg, validate, now=None, fetch=fetch_text, path=DISCOVERY):
    now=now or utcnow()
    data=read_json(path,{})
    existing={board_key(b) for b in cfg["boards"]}
    known=data.setdefault("boards",{})
    queue=data.setdefault("queue",{})
    websites=data.setdefault("websites",{})
    for name,url in SOURCES:
        try:
            body=fetch(url)
            if name=="Early Career Radar":
                for item in json.loads(body).get("companies",{}).values():
                    site=item.get("website","")
                    if isinstance(site,str) and site.startswith("https://") and len(site)<300:
                        websites.setdefault(site,{"company":str(item.get("company",""))[:120],
                            "hiring":bool(item.get("hiring_signal")),"size":item.get("size") or 999})
            found=0
            for b in collect_candidates(name,body):
                key=board_key(b)
                if key not in existing and key not in known and key not in queue:
                    queue[key]={"board":b,"source":name,"first_seen":now.isoformat(),"attempts":0}
                    found+=1
            data.setdefault("sources",{})[name]={"ok":True,"new_candidates":found,"checked":now.isoformat()}
            print(f"Discovery {name}: {found} new candidate boards")
        except Exception as e:
            data.setdefault("sources",{})[name]={"ok":False,"error":type(e).__name__,"checked":now.isoformat()}
            print(f"Discovery {name}: {type(e).__name__}")
    # Discover public career links from the user's own YC company directory.
    checked=0
    for site,entry in sorted(websites.items(),key=lambda p:(p[1].get("last_checked",""),not p[1].get("hiring"),p[0])):
        if checked>=int(cfg.get("discovery_website_budget",6)): break
        if entry.get("next_check","")>now.isoformat(): continue
        checked+=1
        entry["last_checked"]=now.isoformat()
        entry["next_check"]=(now+timedelta(days=30)).isoformat()
        try:
            for b in website_boards(site,entry["company"]):
                key=board_key(b)
                if key not in existing and key not in known and key not in queue:
                    queue[key]={"board":b,"source":"Official company careers (Early Career Radar)","first_seen":now.isoformat(),"attempts":0}
        except (OSError,ValueError): pass
    added=attempted=workday_attempted=0
    health=read_json(ROOT/"board_health.json",{})
    workday_cooldown=max(str(health.get("workday_retry_after") or ""),str(data.get("workday_retry_after") or ""))
    # Daily bounded validation; prioritize startups, defer Workday to its normal scanner.
    for key,entry in sorted(queue.items(),key=lambda p:(p[1].get("last_attempt",""),-p[1]["board"].get("priority",1),p[0])):
        if attempted>=int(cfg.get("discovery_validation_budget",40)): break
        if key in existing or key in known: continue
        if entry.get("retry_after","")>now.isoformat(): continue
        board=entry["board"]
        if board["platform"]=="workday":
            if workday_attempted>=1 or workday_cooldown>now.isoformat(): continue
            workday_attempted+=1
        attempted+=1
        entry["last_attempt"]=now.isoformat(); entry["attempts"]+=1
        try:
            validate(board)
            known[key]={**board,"discovery_source":entry["source"],"validated_at":now.isoformat()}
            added+=1
        except Exception as exc:
            entry["retry_after"]=(now+timedelta(days=min(14,2**min(entry["attempts"],4)))).isoformat()
            entry["error"]=type(exc).__name__
            if isinstance(exc,HTTPError) and exc.code==429:
                if board["platform"]=="workday":
                    # Share the discovery cooldown with main.py's Workday scanner.
                    wait=60
                    raw=exc.headers.get("Retry-After","") if exc.headers else ""
                    if raw.isdigit(): wait=max(wait,int(raw)/60)
                    else:
                        try:
                            from email.utils import parsedate_to_datetime
                            wait=max(wait,(parsedate_to_datetime(raw)-now).total_seconds()/60)
                        except (ValueError,TypeError,OverflowError): pass
                    data["workday_retry_after"]=(now+timedelta(minutes=wait)).isoformat()
                print("Discovery rate limited; stopping validation for this run."); break
    for key in list(queue):
        if key in existing or key in known: del queue[key]
    data["last_run"]=now.isoformat()
    data["last_added"]=added
    atomic_json(path,data)
    print(f"Discovery: {added} validated additions, {len(queue)} queued, {len(known)} total discovered.")
    return data

def all_boards(cfg, path=DISCOVERY):
    merged={board_key(b):b for b in cfg["boards"]}
    for b in read_json(path,{}).get("boards",{}).values():
        merged.setdefault(board_key(b),b)
    return list(merged.values())

def alias_keys(job):
    """Stable native job IDs plus conservative English/Japanese duplicate heuristic."""
    p=urlsplit(job["url"]); board=board_from_link(job["url"]); path=p.path.strip("/")
    keys=set()
    if board:
        parts=path.split("/")
        platform=board["platform"]
        if platform in ("ashby","lever") and len(parts)>=2:
            keys.add(platform+":"+board["slug"].lower()+":"+parts[1].lower())
        elif platform=="greenhouse":
            ids=re.findall(r"(?:jobs/|job/)(\d+)",path)
            ids+= [v for k,v in parse_qsl(p.query) if k=="gh_jid" and v.isdigit()]
            if ids: keys.add(platform+":"+board["slug"].lower()+":"+ids[0])
        elif platform=="workday":
            m=re.search(r"_(R?\d[\w-]*)$",path,re.I)
            if m: keys.add(platform+":"+board["slug"].lower()+":"+m[1].lower())
        elif platform=="smartrecruiters" and len(parts)>=2:
            m=re.match(r"\d+",parts[1])
            if m: keys.add(platform+":"+board["slug"].lower()+":"+m[0])
    # Same employer, same substantive title and same location, no cross-company conflation.
    norm=lambda s: re.sub(r"[^\w]+"," ",s.casefold()).strip()
    title=norm(job.get("title",""))
    title=re.sub(r"\b(?:fy27|2027|internship|intern)\b"," ",title)
    title=re.sub(r"\s+"," ",title).strip()
    loc=norm(job.get("location",""))
    if title and loc and job.get("company"):
        keys.add("semantic:"+norm(job["company"])+":"+title+":"+loc)
    return {"v8:"+hashlib.sha256(x.encode()).hexdigest() for x in keys}

def score(job,match,cfg,now):
    data=any(t in cfg.get("data_priority_terms",[]) or t=="AI/data research" for t in match["terms"])
    p=match.get("posted")
    recent=(now-p).total_seconds() if p else None
    fresh=25 if recent is not None and recent<=86400 else (15 if recent is not None else 0)
    desc=job.get("description","")
    paid=bool(re.search(r"\b(?:paid internship|hourly (?:pay|rate|wage)|salary range|compensation range)\b|時給|有給",desc,re.I))
    return (35 if data else 22)+fresh+(15 if match["grad_status"]=="year listed" else 0)+(10 if not match.get("notes") else 0)+(10 if match.get("priority",1)>=2 else 0)+(5 if paid else 0)

def category(job,match):
    if match.get("review"): return "REVIEW"
    if match.get("japan_notes"): return "JAPAN"
    title=job.get("title","").lower()
    if re.search(r"data science|data scientist|data analy|data engineer|business intelligence",title): return "DATA"
    if match.get("priority",1)>=3: return "STARTUP"
    return "AI"

