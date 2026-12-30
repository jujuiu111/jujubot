import unittest
from unittest.mock import patch
from datetime import datetime, timedelta, timezone
from collections import Counter
from urllib.error import HTTPError
import main
import expansion

NOW=datetime(2026,12,30,18,tzinfo=timezone.utc)
def job(title="Data Science Intern", description="Develop machine learning models. Pursuing a bachelor's degree.", location="San Francisco, CA", **kw):
    return dict(company="Example",title=title,description=description,location=location,
                employment="",url="https://jobs.example.org/job/123",posted_raw=NOW.isoformat(),**kw)

class MatchTests(unittest.TestCase):
    def test_primary(self):
        self.assertFalse(main.match_job(job())["secondary"])
    def test_secondary_technology(self):
        m=main.match_job(job("Summer Technology Intern","Build data pipelines using Python and SQL."))
        self.assertTrue(m["secondary"])
    def test_secondary_no_technical(self):
        self.assertIsNone(main.match_job(job("Summer Technology Intern","Attend meetings and prepare presentations.")))
    def test_product_analytics_secondary(self):
        self.assertTrue(main.match_job(job("Product Management Intern","Analyze user data analytics and build dashboards."))["secondary"])
    def test_explicit_non_target(self):
        self.assertIsNone(main.match_job(job("Data Science Intern",location="Albuquerque, NM")))
    def test_graduate_only(self):
        self.assertIsNone(main.match_job(job("PhD Data Science Intern")))
    def test_precheck(self):
        self.assertTrue(main.match_job(job("Technology Intern",""),precheck=True)["secondary"])
    def test_nonintern(self):
        self.assertIsNone(main.match_job(job("Senior Data Scientist")))
    def test_wrong_term(self):
        self.assertIsNone(main.match_job(job("Summer 2028 Data Science Intern")))
    def test_catchup(self):
        j=job()
        for days,status in [(0,"fresh"),(7,"fresh"),(8,"catchup"),(14,"catchup"),(15,"stale")]:
            j["posted_raw"]=(NOW-timedelta(days=days)).isoformat()
            self.assertEqual(main.freshness(j,NOW)[0],status)
    def test_unknown(self):
        j=job();j["posted_raw"]=None
        self.assertEqual(main.freshness(j,NOW),("unknown",None))
    def test_workday_labels(self):
        j=job(posted_days=10)
        self.assertEqual(main.freshness(j,NOW)[0],"catchup")
        j["posted_days"]=None;j["posted_raw"]=None
        self.assertEqual(main.freshness(j,NOW)[0],"unknown")
    def test_unknown_label(self):
        j=job();j["posted_raw"]=None
        m=main.match_job(j);m["first_observed"]=NOW.isoformat()
        self.assertIn("publication date unverified",main.format_message(j,m)["embeds"][0]["description"])
    def test_cadence(self):
        def b(p):return dict(platform="ashby",slug=str(p),priority=p)
        self.assertEqual([expansion.board_interval(b(i),{}) for i in (1,2,3)],[60,30,15])
    def test_backoff(self):
        a=dict(platform="workday",slug="a",wd=1,site="External")
        b=dict(platform="workday",slug="b",wd=1,site="External")
        h={}
        err=HTTPError("https://example.com",429,"limited",{"Retry-After":"3600"},None)
        expansion.record_board(h,a,NOW,err)
        self.assertEqual(expansion.select_boards([a,b],h,NOW,{},force=True)[1],[b])
    @patch("main.workday_fetch")
    def test_workday_undated_details(self, fetch):
        fetch.side_effect=[{"jobPostings":[{"title":"Technology Intern","externalPath":"/job/A","locationsText":"San Francisco, CA","postedOn":None}],"total":1},
                           {"jobPostingInfo":{"jobDescription":"Build machine learning models.","location":"San Francisco"}}]
        b=dict(company="Example",platform="workday",slug="example",wd=1,site="External",search_terms=["intern"])
        jobs=main.get_workday_jobs(b)
        self.assertEqual(len(jobs),1);self.assertIsNone(jobs[0]["posted_raw"])
    @patch("main.fetch_json")
    def test_smartrecruiters_unknown(self, fetch):
        fetch.side_effect=[{"content":[{"id":"1","name":"Technology Intern","location":{"city":"San Francisco"},"releasedDate":None}],"totalFound":1},
                           {"jobAd":{"sections":{"jobDescription":{"text":"Build machine learning models."}}}},
                           {"content":[],"totalFound":0}]
        j=main.get_smartrecruiters_jobs(dict(company="Example",slug="example"))
        self.assertEqual(len(j),1);self.assertIsNone(j[0]["posted_raw"])


class ScannerIntegration(unittest.TestCase):
    def test_full_scan_and_repeat(self):
        import tempfile, json, sys
        from pathlib import Path
        from contextlib import redirect_stdout
        from io import StringIO
        from unittest.mock import patch
        board=dict(company="Example",platform="ashby",slug="example",priority=3)
        current=datetime.now(timezone.utc)
        jobs=[]
        for i,(title,desc,date) in enumerate([
            ("Data Science Intern","Develop machine learning models.",current.isoformat()),
            ("Technology Intern","Build data pipelines using Python.",current.isoformat()),
            ("ML Intern","Train machine learning models.",None),
            ("Data Analyst Intern","Analyze data analytics.",(current-timedelta(days=10)).isoformat()),
        ]):
            j=job(title,desc);j["url"]=f"https://jobs.example.org/job/{i}";j["posted_raw"]=date
            jobs.append(j)
        with tempfile.TemporaryDirectory() as temp:
            state=Path(temp)/"seen_jobs.json";health=Path(temp)/"board_health.json"
            with patch.object(main,"STATE",state),patch.object(main,"HEALTH",health),patch.object(main.v8,"all_boards",return_value=[board]),patch.object(main,"get_jobs",return_value=jobs),patch.object(main.v8,"read_json",return_value={}),patch.object(main,"send_discord") as sender,patch.object(main.time,"sleep"),patch.object(sys,"argv",["main.py"]),redirect_stdout(StringIO()):
                main.main()
                first=sender.call_count
                self.assertEqual(first,4)
                self.assertEqual(json.loads(health.read_text())["last_scan"]["sent"],4)
                self.assertGreaterEqual(len(json.loads(state.read_text())),4)
                main.main()
                self.assertEqual(sender.call_count,first)

if __name__=="__main__":
    unittest.main()
