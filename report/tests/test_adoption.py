import datetime as dt
import unittest

from report import adoption, rules


class Adoption(unittest.TestCase):
    def test_owner_monitor_discovery_and_duplicates_do_not_inflate_calls(self):
        row = {"day":"2026-12-13","client":"claude-code","class":"assistant","channel":"claude-plugin",
               "tool":"check_tfvars","method":"tools/call","outcome":"findings","event_id":"a"}
        samples = [row, row, dict(row, method="initialize",event_id="b"), dict(row, method="tools/list",event_id="c")]
        for kind in ["internal","review","crawler","script","monitor","other"]:
            samples.append(dict(row,event_id=kind,**{"class":kind}))
        logs = adoption.summarize(samples)
        hog = adoption.summarize(samples[:-1])
        self.assertEqual(logs["calls"][0]["calls"],1)
        self.assertEqual(logs["connects"][0]["n"],1)
        self.assertEqual(logs["duplicates"],1)
        sources = {key:dict(data=value,ok=True,as_of="") for key,value in [("logs",logs),("posthog",hog)]}
        adoption.reconcile(sources)
        self.assertEqual(logs["comparison"]["logs_only"],1)
        self.assertNotIn("_event_ids",hog)
        model = rules.build(dt.date(2026,12,13),sources)
        self.assertIn("validation findings",str(model["stuck"]))
        self.assertIn("usage-difference",[a["key"] for a in model["actions"]])

    def test_monthly_comparisons_require_two_complete_periods(self):
        day=dt.date(2027,3,1)
        series={(day-dt.timedelta(days=i)).isoformat():2 if i < 30 else 1 for i in range(60)}
        self.assertEqual(adoption.trend(series,day,30),"60 vs 30 (+30)")
        series.pop("2027-01-15")
        self.assertEqual(adoption.trend(series,day,30),"60 (prior period incomplete)")
        series.pop("2027-02-27")
        self.assertEqual(adoption.trend(series,day,30),"insufficient history")

    def test_review_like_run_is_separate_and_unrelated_calls_survive(self):
        names = ["try_eksplane", "what_is_tested", "check_tfvars", "review_plan",
                 "search_docs", "search_docs", "release_info"]
        def sequence(interval):
            return [dict({"class":"assistant"}, method="tools/call", day="2026-12-13", tool=name,
                         client="openai-mcp", micros=i*interval) for i,name in enumerate(names)]
        quick = adoption.summarize(sequence(8_000_000))
        self.assertEqual(quick["calls"][0]["calls"], 1)
        self.assertEqual(quick["marked"][0]["purpose"], "possible_review")
        self.assertEqual(quick["marked"][0]["n"], 6)
        self.assertEqual(adoption.summarize(sequence(30_000_000))["calls"][0]["calls"], 7)

    def test_publisher_accounts_and_chart_days_remain_separate(self):
        day = dt.date(2026,12,13)
        active = {(day-dt.timedelta(days=i)).isoformat():int(i<3) for i in range(28)}
        data = {"through":day.isoformat(),
                "plugin":{"installs":42,"installers":36,"new_30d":2,"active_7d":2,"active_28d":2,
                          "uses_30d":7,"uninstalls_30d":1,"active_by_day":active},
                "connector":{"attempted_30d":7,"connected_30d":6,"calling_30d":1,
                             "calls_30d":4,"callers_by_day":active}}
        model = rules.build(day,{"claude":{"ok":True,"data":data,"as_of":""}})
        self.assertIn("36 lifetime installer accounts",model["headline"])
        self.assertIn("1 extra active account-day ",str(model["insights"]))
        self.assertIn("5 connected Claude accounts",str(model["stuck"]))
        self.assertIn("usage not readable",model["subject"])

    def test_provider_lag_is_not_a_zero(self):
        day = dt.date(2026,12,14)
        data = {"stars":0, "forks":0, "views":{"2026-12-13":[4,3]}, "clones":{"2026-12-14":[0,0]}}
        model = rules.build(day,{"github":{"ok":True,"data":data,"as_of":""}})
        rows = {r[0]:r for r in model["funnel"]}
        self.assertEqual(rows["GitHub visitors"][1],"pending")
        self.assertIn("2026-12-13", rows["GitHub visitors"][4])
        self.assertEqual(rows["GitHub clones"][1],"0")
