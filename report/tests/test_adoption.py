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
