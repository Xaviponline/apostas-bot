"""Run only in an isolated environment with pinned Penaltyblog.
Synthetic data, NOT evidence of real-world model accuracy.
"""
import unittest
from datetime import datetime,timedelta
from importlib.metadata import version
from math import isclose
import numpy as np
from research_lab.pb_reference import (TZ,PB_VERSION,MODELS,training_rows,fit,predict)

CUT=datetime(2026,12,15,9,tzinfo=TZ)

def history():
    rng=np.random.default_rng(251)
    rows=[]
    # 6 teams, 5 full double round robins, 150 FT games, chronological.
    for rep in range(5):
        for h in range(1,7):
            for a in range(1,7):
                if h==a:continue
                n=len(rows)
                rows.append(dict(event_id=n+1,liga_codigo=39,season=2026,
                    casa_id=h,fora_id=a,status="FT",
                    timestamp=(CUT-timedelta(days=150-n)).timestamp(),
                    golos_casa=int(rng.poisson(1.3+.12*h)),
                    golos_fora=int(rng.poisson(.9+.11*a))))
    return rows

def target(**kw):
    d=dict(event_id=999,liga_codigo=39,season=2026,casa_id=1,fora_id=2,status="NS",
           timestamp=(CUT+timedelta(hours=3)).timestamp())
    d.update(kw)
    return d

class PB1Smoke(unittest.TestCase):
    def test_temporal_and_identity_guards(self):
        rows=history()
        future=dict(rows[0],event_id=1000,timestamp=(CUT+timedelta(hours=1)).timestamp())
        same=dict(rows[1],event_id=1001,timestamp=(CUT-timedelta(hours=1)).timestamp())
        self.assertEqual(training_rows(rows,CUT,39,2026),
                         training_rows(rows+[future,same],CUT,39,2026))
        with self.assertRaises(ValueError):training_rows(rows+[rows[0]],CUT,39,2026)
        with self.assertRaises(ValueError):training_rows(rows+[dict(future,season=2025)],CUT,39,2026)

    def test_actual_library_fit_and_market_grid(self):
        self.assertEqual(version("penaltyblog"),PB_VERSION)
        fitted=fit(history(),CUT,39,2026)
        self.assertEqual(fitted["n"],150)
        res=predict(target(),fitted)
        self.assertEqual(set(res),set(MODELS))
        for name, result in res.items():
            p=result["probabilities"]
            self.assertTrue(isclose(sum(p[k] for k in ("Vitória Casa","Empate","Vitória Fora")),1,abs_tol=1e-10))
            self.assertTrue(isclose(p["Under 2.5 Golos"]+p["Over 2.5 Golos"],1,abs_tol=1e-10))
            self.assertGreaterEqual(p["Under 3.5 Golos"],p["Under 2.5 Golos"])
            self.assertTrue(isclose(p["1X (Casa ou Empate)"],p["Vitória Casa"]+p["Empate"],abs_tol=1e-10))
            self.assertTrue(isclose(p["X2 (Empate ou Fora)"],p["Empate"]+p["Vitória Fora"],abs_tol=1e-10))
            print(name, "synthetic FT",fitted["n"],"mass",result["raw_mass"],
                  "U2.5",round(p["Under 2.5 Golos"],6))
        for invalid in [target(casa_id=99),target(event_id=1),target(timestamp=CUT.timestamp()),
                        target(season=2025),target(status="FT")]:
            with self.assertRaises(ValueError):predict(invalid,fitted)

if __name__=="__main__":
    unittest.main()
