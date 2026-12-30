"""Independent scheduler entry point, using a least-privilege GitHub token.
Run every 15 minutes from an always-on host. Token is never printed.
"""
import json
import os
import sys
from datetime import datetime, timezone
from urllib.request import Request, urlopen
from urllib.error import HTTPError, URLError

REPO = os.environ.get("JUJUBOT_REPO", "jujuiu111/jujubot")
API = f"https://api.github.com/repos/{REPO}"
TOKEN = os.environ.get("JUJUBOT_GITHUB_TOKEN")
WORKFLOW = "jujubot.yml"

def api(path, data=None):
    req = Request(API+path, data=json.dumps(data).encode() if data is not None else None,
                  headers={"Authorization":f"Bearer {TOKEN}","Accept":"application/vnd.github+json",
                           "Content-Type":"application/json","X-GitHub-Api-Version":"2022-11-28",
                           "User-Agent":"JujuBot-scheduler"})
    with urlopen(req, timeout=20) as res:
        return json.load(res) if res.status!=204 else None

def main():
    if not TOKEN:
        raise SystemExit("Set JUJUBOT_GITHUB_TOKEN in your scheduler's secret store.")
    # Avoid redundant scheduling if the GitHub backup already launched a scan.
    runs=api(f"/actions/workflows/{WORKFLOW}/runs?per_page=10&branch=main")["workflow_runs"]
    for run in runs:
        if run["status"] in ("queued","in_progress","waiting","pending","requested"):
            if run["event"]!="pull_request":
                print("A scan is already queued/running; skipping.")
                return
    try:
        health=api("/contents/board_health.json?ref=main")
        import base64
        last=json.loads(base64.b64decode(health["content"])).get("last_successful_scan")
        age=(datetime.now(timezone.utc)-datetime.fromisoformat(last)).total_seconds()
        if age<12*60:
            print("Successful scan within 12 minutes; skipping redundant dispatch.")
            return
    except (HTTPError, ValueError, KeyError, TypeError):
        print("Unable to verify health; requesting backup scan.")
    api(f"/actions/workflows/{WORKFLOW}/dispatches",{"ref":"main","inputs":{"mode":"scheduled-alerts"}})
    print("GitHub accepted scan dispatch; completion is not yet confirmed.")

if __name__=="__main__":
    try:
        main()
    except (HTTPError,URLError,TimeoutError) as error:
        print(f"Scheduler request failed: {getattr(error,'code',type(error).__name__)}",file=sys.stderr)
        sys.exit(1)
