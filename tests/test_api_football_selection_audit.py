import unittest
from datetime import datetime,timedelta
from unittest.mock import Mock,patch

from fonte_api_football_shadow import TZ
from api_football_same_day_shadow import report
from test_api_football_same_day_shadow import fixture,STATUS

NOW=datetime(2026,12,18,9,tzinfo=TZ)

class SelectionAuditTests(unittest.TestCase):
    def run_round(self, sink=None, saved=1):
        future=[fixture(i,ko=NOW+timedelta(hours=3)) for i in range(1,5)]
        history=[fixture(100+i,ko=NOW-timedelta(days=i+1),status="FT",
                         gh=2,ga=1) for i in range(45)]
        def analyse(j,hist,exclusions):
            p={1:.70,2:.68,3:.51,4:None}[j["event_id"]]
            if p is None:return None
            return {"qualidade":100,"probabilidades":{"Under 2.5 Golos":p}}
        capture=Mock(return_value=saved)
        with patch.dict("os.environ",{"API_FOOTBALL_KEY":"never_echo"}),patch(
            "api_football_same_day_shadow._pedir",side_effect=[
                (STATUS,None),({"response":future},None),({"response":history},None)
            ]) as api,patch("api_football_same_day_shadow._analise",side_effect=analyse),patch(
            "api_football_same_day_shadow.PANEL_CAP",1):
            output=report(NOW,Mock(),clock=lambda:NOW,capture=capture,audit_capture=sink)
        self.assertEqual(api.call_count,3)
        return output,capture.call_args.args[1]

    def test_captures_rejected_and_ranked_without_changing_panel(self):
        sink=Mock()
        _,baseline=self.run_round()
        out,panel=self.run_round(sink)
        self.assertEqual(panel,baseline)
        self.assertEqual(len(panel),1)
        self.assertIn("SA1: snapshot experimental entregue",out)
        sink.assert_called_once()
        packet=sink.call_args.args[0]
        self.assertEqual(len(packet["sha256"]),64)
        rows=packet["payload"]["records"]
        self.assertEqual([r["stage"] for r in rows],
                         ["panel","ranked_not_panel","scored_not_selected","not_scored"])
        self.assertEqual(rows[0]["rank"],1)
        self.assertEqual(rows[1]["candidate_rank"],2)
        self.assertAlmostEqual(rows[2]["markets"]["Under 2.5 Golos"]["adjusted"],.508)
        self.assertEqual(rows[3]["markets"],{})
        self.assertNotIn("never_echo",str(packet))
        self.assertNotIn("raw': {'fixture'",str(packet))

    def test_partial_capture_does_not_audit(self):
        sink=Mock()
        self.run_round(sink,saved=0)
        sink.assert_not_called()

    def test_sink_error_does_not_change_panel(self):
        out,panel=self.run_round(Mock(side_effect=RuntimeError("test")))
        self.assertIn("snapshot indisponível; R3 preservado",out)
        self.assertEqual(len(panel),1)
