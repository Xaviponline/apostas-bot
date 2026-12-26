import json
import tempfile
import unittest
from contextlib import closing
from datetime import datetime,timedelta
from pathlib import Path
from unittest.mock import Mock,patch

from fonte_api_football_shadow import TZ
from api_football_recovery_auto_shadow import run,_connect
from test_api_football_same_day_shadow import fixture,STATUS

NOW=datetime(2026,12,18,9,tzinfo=TZ)

class PBProducerTests(unittest.TestCase):
    def generate(self,path,sink=None):
        history=[]
        for _ in range(3):
            for h in range(1,7):
                for a in range(1,7):
                    if h==a:continue
                    i=len(history)
                    history.append(fixture(100+i,ko=NOW-timedelta(days=i+1),status="FT",
                        gh=1+i%3,ga=i%2,home=h,away=a))
        history.append(fixture(999,ko=NOW-timedelta(hours=3),status="FT",gh=9,ga=9))
        upcoming=fixture(1,ko=NOW+timedelta(hours=3))
        analysis={"qualidade":100,"probabilidades":{"Under 2.5 Golos":.7}}
        with patch.dict("os.environ",{"API_FOOTBALL_KEY":"never_echo"}),patch(
            "api_football_same_day_shadow._pedir",side_effect=[
                (STATUS,None),({"response":[upcoming]},None),({"response":history},None)
            ]) as api,patch("api_football_same_day_shadow._analise",return_value=analysis) as analyse:
            out=run(path,True,False,NOW,Mock(),clock=lambda:NOW,pb_capture=sink)
            self.assertEqual(api.call_count,3)
            self.assertEqual(len(analyse.call_args.args[1]),70)
        return out

    def test_exact_persisted_pair_and_prior_day_history(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/"r3"
            sink=Mock()
            self.generate(p,sink)
            sink.assert_called_once()
            packets,excluded=sink.call_args.args
            self.assertEqual(excluded,[])
            self.assertEqual(len(packets),1)
            packet=packets[0]["payload"]
            self.assertEqual(len(packet["history"]),90)
            self.assertNotIn(999,{r["event_id"] for r in packet["history"]})
            self.assertNotIn("never_echo",str(packet))
            self.assertNotIn("raw",packet["history"][0])
            with closing(_connect(p)) as db:
                row=db.execute("SELECT market,prob,rank FROM predictions WHERE id=1").fetchone()
                w=db.execute("SELECT probs FROM weighted_w1 WHERE id=1").fetchone()
            t=packet["targets"][0]
            self.assertEqual((t["market"],t["r3"],t["rank"]),tuple(row))
            self.assertEqual(t["w1"],json.loads(w[0])[t["market"]])
            with patch("api_football_same_day_shadow._pedir") as api:
                run(p,True,False,NOW,Mock(),clock=lambda:NOW,pb_capture=sink)
                api.assert_not_called()
            sink.assert_called_once()

    def test_sink_failure_preserves_r3(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/"r3"
            out=self.generate(p,Mock(side_effect=RuntimeError))
            self.assertIn("R3 preservado",out)
            with closing(_connect(p)) as db:
                self.assertEqual(db.execute("SELECT COUNT(*) FROM predictions").fetchone()[0],1)
