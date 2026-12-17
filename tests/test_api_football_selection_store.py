import tempfile
import unittest
from contextlib import closing
from datetime import datetime,timedelta
from pathlib import Path
from unittest.mock import Mock,patch

from fonte_api_football_shadow import TZ
from api_football_recovery_auto_shadow import run,_connect
from api_football_selection_store import archive_path,enabled,metrics,summary
from test_api_football_same_day_shadow import fixture,STATUS

NOW=datetime(2026,12,18,9,tzinfo=TZ)
KO=NOW+timedelta(hours=3)

class SelectionStoreTests(unittest.TestCase):
    def generate(self,path,now=NOW):
        future=[fixture(i,ko=now+timedelta(hours=3)) for i in range(1,5)]
        history=[fixture(100+i,ko=now-timedelta(days=i+1),status="FT",
                         gh=2,ga=1) for i in range(45)]
        def analyse(j,hist,exclusions):
            p={1:.70,2:.68,3:.51,4:None}[j["event_id"]]
            if p is None:return None
            return {"qualidade":100,"probabilidades":{"Under 2.5 Golos":p}}
        with patch.dict("os.environ",{"API_FOOTBALL_KEY":"never_echo"}),patch(
            "api_football_same_day_shadow._pedir",side_effect=[
                (STATUS,None),({"response":future},None),({"response":history},None)
            ]) as api,patch("api_football_same_day_shadow._analise",side_effect=analyse),patch(
            "api_football_same_day_shadow.PANEL_CAP",1):
            out=run(path,True,False,now,Mock(),clock=lambda:now)
        self.assertEqual(api.call_count,3)
        return out

    def test_pregame_capture_and_reuse_result_response(self):
        with tempfile.TemporaryDirectory() as d:
            path=Path(d)/"r3.sqlite3"
            out=self.generate(path)
            self.assertIn("SA1: snapshot experimental entregue",out)
            m=metrics(archive_path(path))
            self.assertEqual(m["rounds"],1)
            self.assertEqual(sum(m["counts"].values()),4)
            self.assertEqual(m["counts"]["panel","pending"],1)
            self.assertEqual(m["counts"]["scored_not_selected","pending"],1)
            # Duplicate completed day cannot query or re-enroll.
            with patch("api_football_same_day_shadow._pedir") as api:
                run(path,True,False,NOW,Mock(),clock=lambda:NOW)
                api.assert_not_called()
            later=NOW+timedelta(days=1)
            finished=[fixture(1,ko=KO,status="FT",gh=1,ga=0),
                      fixture(2,ko=KO,status="PST"),
                      fixture(3,ko=KO,status="FT",gh=2,ga=1),
                      fixture(4,ko=KO,status="FT",gh=1,ga=0,home=99)]
            with patch.dict("os.environ",{"API_FOOTBALL_KEY":"never_echo"}),patch(
                "api_football_recovery_auto_shadow._pedir",side_effect=[
                    (STATUS,None),({"response":finished},None)]) as api:
                out=run(path,False,True,later,Mock(),clock=lambda:later)
                self.assertEqual(api.call_count,2)
            self.assertIn("Acertos 1",out)
            m=metrics(archive_path(path))
            self.assertEqual(m["scored_events"],2)
            self.assertEqual(m["scored_days"],1)
            self.assertEqual(m["counts"]["ranked_not_panel","void"],1)
            self.assertEqual(m["counts"]["not_scored","pending"],1)
            self.assertAlmostEqual(m["stats"]["panel","Under 2.5 Golos"][1],(.66-1)**2)
            self.assertAlmostEqual(m["stats"]["scored_not_selected","Under 2.5 Golos"][1],.508**2)
            self.assertIn("2/200",summary(archive_path(path)))
            with closing(_connect(path)) as db:
                row=db.execute("SELECT id,state FROM predictions").fetchall()
                self.assertEqual([tuple(r) for r in row],[(1,"settled")])

    def test_before_window_no_archive_and_sink_failure_isolated(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/"old"
            self.assertFalse(enabled(NOW-timedelta(days=1)))
            self.generate(p,NOW-timedelta(days=1))
            self.assertFalse(archive_path(p).exists())
            p=Path(d)/"failed"
            with patch("api_football_selection_store.save",side_effect=RuntimeError):
                out=self.generate(p)
            self.assertIn("R3 preservado",out)
            with closing(_connect(p)) as db:
                self.assertEqual(db.execute("SELECT COUNT(*) FROM predictions").fetchone()[0],1)
