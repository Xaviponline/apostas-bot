import tempfile
import unittest
from contextlib import closing
from datetime import datetime,timedelta
from pathlib import Path
from math import isclose

from fonte_api_football_shadow import TZ
from api_football_weighted_strength import fit,predict
from api_football_recovery_auto_shadow import _connect,_freeze
from api_football_weighted_view import detail,report
from test_api_football_recovery_odds_shadow import J,NOW,M

def sample():
    rows=[]
    for i in range(32):
        h,a=(J["casa_id"],J["fora_id"]) if i%2==0 else (J["fora_id"],J["casa_id"])
        rows.append(dict(event_id=1000+i,liga_codigo=J["liga_codigo"],season=J["season"],
                         timestamp=(NOW-timedelta(days=i+1)).timestamp(),casa_id=h,fora_id=a,
                         golos_casa=2 if i%2==0 else 1,golos_fora=0 if i%2==0 else 3))
    return rows

class WeightedTests(unittest.TestCase):
    def test_temporal_and_scope_guards(self):
        rows=sample()
        w=fit(rows,NOW,J["liga_codigo"],J["season"])
        self.assertIsNotNone(w)
        p=predict(J,w,NOW)
        self.assertIsNotNone(p)
        q=p["probabilities"]
        self.assertTrue(isclose(q["Vitória Casa"]+q["Empate"]+q["Vitória Fora"],1))
        self.assertTrue(isclose(q[M]+q["Over 2.5 Golos"],1))
        self.assertGreaterEqual(q["Under 3.5 Golos"],q[M])
        extra=dict(rows[0],event_id=9999,timestamp=NOW.timestamp()-60,golos_casa=99)
        self.assertEqual(fit(rows+[extra],NOW,J["liga_codigo"],J["season"]),w)
        extra=dict(extra,timestamp=rows[0]["timestamp"],liga_codigo=99999)
        self.assertEqual(fit(rows+[extra],NOW,J["liga_codigo"],J["season"]),w)
        self.assertIsNone(fit(rows[:5],NOW,J["liga_codigo"],J["season"]))
        self.assertIsNone(predict(dict(J,casa_id=999999),w,NOW))
        self.assertIsNone(predict(dict(J,timestamp=NOW.timestamp()-1),w,NOW))
        with self.assertRaises(ValueError):fit(rows+[rows[0]],NOW,J["liga_codigo"],J["season"])

    def test_recent_results_change_strength_more_than_old(self):
        rows=sample()
        base=predict(J,fit(rows,NOW,J["liga_codigo"],J["season"]),NOW)["lh"]
        newer=[dict(r) for r in rows];older=[dict(r) for r in rows]
        newer[0]["golos_casa"]+=3
        older[30]["golos_casa"]+=3
        a=predict(J,fit(newer,NOW,J["liga_codigo"],J["season"]),NOW)["lh"]
        b=predict(J,fit(older,NOW,J["liga_codigo"],J["season"]),NOW)["lh"]
        self.assertGreater(a-base,b-base)

    def test_immutable_companion_and_settlement(self):
        with tempfile.TemporaryDirectory() as t:
            path=Path(t)/"r3"
            w=predict(J,fit(sample(),NOW,J["liga_codigo"],J["season"]),NOW)
            with closing(_connect(path,True)) as db:
                with db:db.execute("INSERT INTO runs VALUES(?,9,'running')",(NOW.date().isoformat(),))
                self.assertEqual(_freeze(db,NOW.date(),[({"mercado":M,"probabilidade":.65,"weighted_candidate":w},J)],NOW,9,lambda:NOW),1)
                r=db.execute("SELECT * FROM predictions").fetchone()
                self.assertEqual(r["prob"],.65)
                self.assertIn("W1 candidato",detail(db,r))
                before=tuple(db.execute("SELECT * FROM weighted_w1").fetchone())
                self.assertEqual(_freeze(db,NOW.date(),[({"mercado":M,"probabilidade":.5,"weighted_candidate":w},J)],NOW,9,lambda:NOW),0)
                self.assertEqual(tuple(db.execute("SELECT * FROM weighted_w1").fetchone()),before)
                with db:db.execute("UPDATE predictions SET state='settled',gh=1,ga=0")
            self.assertIn("1 liquidados comparáveis",report(path))
            self.assertIn("Brier/LogLoss",report(path))
