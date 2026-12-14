import tempfile
import unittest
from contextlib import closing
from datetime import datetime,timedelta
from pathlib import Path
import json

from fonte_api_football_shadow import TZ
from api_football_recovery_auto_shadow import _connect
from api_football_r3_comparison_shadow import report,_selection_diagnostic

NOW=datetime(2026,12,14,9,tzinfo=TZ)

class SelectionDiagnosticTests(unittest.TestCase):
    def row(self,id,rank,p,y,**changes):
        ko=(NOW-timedelta(days=1)).timestamp()
        row=dict(id=id,day="2026-12-13",liga=39,season=2026,home=1,away=2,
                 captured=ko-3600,ko=ko,market="Under 2.5 Golos",prob=p,rank=rank,
                 state="settled",gh=0 if y else 3,ga=0,
                 w_version=None,w_capture=None,w_probs=None)
        row.update(changes)
        return row

    def test_strata_include_missing_w1_and_reject_invalid(self):
        rows=[self.row(1,1,.7,0),self.row(2,5,.6,1),
              self.row(3,9,.5,1),self.row(4,12,.8,0),
              self.row(5,13,.9,1),self.row(6,2,.8,1,state="pending"),
              self.row(7,3,.8,1,captured=NOW.timestamp())]
        s="\n".join(_selection_diagnostic(rows,NOW))
        self.assertIn("R3 válidas 4 | inválidas 2",s)
        self.assertIn("Total: n=4, P 65.0%, real 50.0%, gap +15.0pp",s)
        self.assertIn("1–4: n=1, P 70.0%, real 0.0%",s)
        self.assertIn("5–8: n=1, P 60.0%, real 100.0%",s)
        self.assertIn("9–12: n=2, P 65.0%, real 50.0%",s)
        self.assertIn("70–<80%: n=1",s)
        self.assertIn("≥80%: n=1",s)
        self.assertIn("50–<60%: n=1",s)
        self.assertIn("Brier 0.250",s)

    def test_report_read_only_and_pair_coverage(self):
        with tempfile.TemporaryDirectory() as tmp:
            path=Path(tmp)/"r3.sqlite3"
            rows=[self.row(1,1,.7,0),self.row(2,2,.6,1)]
            with closing(_connect(path,True)) as db,db:
                for r in rows:
                    db.execute("""INSERT INTO predictions
                       (id,day,liga,season,home,away,ko,captured,name,league,market,prob,rank,state,gh,ga)
                       VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                       (r["id"],r["day"],r["liga"],r["season"],r["home"],r["away"],r["ko"],r["captured"],
                        "A vs B","League",r["market"],r["prob"],r["rank"],r["state"],r["gh"],r["ga"]))
                db.execute("INSERT INTO weighted_w1 VALUES(?,?,?,?,?,?,?,?,?,?)",
                           (1,"W1",rows[0]["captured"],json.dumps({"Under 2.5 Golos":.5}),1,1,50,5,3,3))
            before=path.read_bytes()
            s=report(path,NOW)
            self.assertIn("R3 válidas 2 | inválidas 0",s)
            self.assertIn("Par 1–4: 1/2 | B R3/W1 0.490/0.250",s)
            self.assertEqual(path.read_bytes(),before)
            with closing(_connect(path,True)) as db,db:
                db.execute("DROP TABLE weighted_w1")
            before=path.read_bytes()
            s=report(path,NOW)
            self.assertIn("W1 ainda sem arquivo",s)
            self.assertIn("R3 válidas 2",s)
            self.assertEqual(path.read_bytes(),before)
