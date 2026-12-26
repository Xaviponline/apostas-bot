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
    def test_00_dixon_coles_optimizer_diagnostic(self):
        # Diagnostic only: fixed original history, no change to adapter or gate.
        from penaltyblog.models import DixonColesGoalModel
        rows=training_rows(history(),CUT,39,2026)
        gh=np.asarray([r[4] for r in rows],dtype=int)
        ga=np.asarray([r[5] for r in rows],dtype=int)
        home=np.asarray([str(r[1]) for r in rows])
        away=np.asarray([str(r[2]) for r in rows])
        w=np.asarray([r[-1] for r in rows])
        options={"maxiter":1000,"ftol":1e-9}
        probe=DixonColesGoalModel(gh,ga,home,away,weights=w)
        # Private upstream methods used ONLY to diagnose the pinned version.
        x=np.asarray(probe._params,dtype=float).copy()
        analytic=np.asarray(probe._gradient(x),dtype=float)
        step=1e-5
        central=np.asarray([(probe._loss_function(x+step*e)-
                             probe._loss_function(x-step*e))/(2*step)
                            for e in np.eye(len(x))])
        self.assertTrue(np.isfinite(analytic).all() and np.isfinite(central).all())
        print("PB1 DC initial analytic gradient:",analytic.tolist(),flush=True)
        print("PB1 DC initial central gradient:",central.tolist(),flush=True)
        print("PB1 DC gradient max abs difference:",
              float(np.max(np.abs(analytic-central))),flush=True)
        for use_gradient in (True,False):
            model=DixonColesGoalModel(gh,ga,home,away,weights=w)
            label="analytic" if use_gradient else "numeric"
            try:
                model.fit(use_gradient=use_gradient,minimizer_options=options.copy())
            except ValueError as exc:
                result=model._res
                print("PB1 DC",label,"FAILED",str(exc),
                      "iterations",getattr(result,"nit",None),
                      "objective",getattr(result,"fun",None),flush=True)
                continue
            result=model._res
            self.assertTrue(model.fitted and result.success)
            self.assertTrue(np.isfinite(model.params_array).all())
            self.assertTrue(np.isfinite(model.loglikelihood))
            masses=[]; invalid=0
            for h in model.teams:
                for a in model.teams:
                    if h==a:continue
                    grid=np.asarray(model.predict(str(h),str(a),max_goals=20,
                                                  normalize=False).grid,dtype=float)
                    mass=float(grid.sum())
                    masses.append(mass)
                    if (grid.shape!=(20,20) or not np.isfinite(grid).all()
                            or (grid<0).any() or not 1-1e-6<=mass<=1+1e-9):
                        invalid+=1
            print("PB1 DC",label,"CONVERGED","iterations",result.nit,
                  "objective",float(result.fun),"grids",len(masses),
                  "invalid grids",invalid,"mass min/max",min(masses),max(masses),
                  flush=True)
        # Original end-to-end smoke below is unchanged and remains mandatory.

    def test_handoff_round_trip_and_guards(self):
        from copy import deepcopy
        from research_lab.pb_handoff import build_packet, validate_packet, evaluate
        rows=[dict(r,raw={"secret":"must not leave producer"},casa="ignored")
              for r in history()]
        selected=[{"fixture":target(raw={"private":"ignored"}),
                   "market":"Under 2.5 Golos","r3":.66,"w1":.59,"rank":1}]
        cap=CUT+timedelta(minutes=1)
        kwargs=dict(league=39,season=2026,cutoff=CUT,observed=CUT,captured=cap)
        packet=build_packet(rows,selected,**kwargs)
        self.assertNotIn("secret",str(packet))
        self.assertNotIn("private",str(packet))
        self.assertEqual(len(packet["payload"]["history"]),150)
        res=evaluate(packet,clock=lambda:cap+timedelta(minutes=1))
        self.assertEqual(res["input_sha256"],packet["sha256"])
        rec=res["records"][0]
        self.assertEqual((rec["event_id"],rec["market"],rec["r3"],rec["w1"]),
                         (999,"Under 2.5 Golos",.66,.59))
        self.assertEqual(set(rec["pb"]),set(MODELS))
        self.assertTrue(all(0<=p<=1 for p in rec["pb"].values()))
        bad=deepcopy(packet)
        bad["payload"]["history"][0]["golos_casa"]+=1
        with self.assertRaises(ValueError):validate_packet(bad,cap)
        with self.assertRaises(ValueError):validate_packet(packet,CUT)
        with self.assertRaises(ValueError):validate_packet(packet,CUT+timedelta(hours=3))
        with self.assertRaises(ValueError):build_packet(rows,selected*2,**kwargs)
        with self.assertRaises(ValueError):build_packet(rows,[dict(selected[0],w1=float("nan"))],**kwargs)
        with self.assertRaises(ValueError):build_packet(rows,[dict(selected[0],fixture=target(event_id=1))],**kwargs)
        with self.assertRaises(ValueError):build_packet(rows,[dict(selected[0],fixture=target(season=2025))],**kwargs)
        times=iter([cap,CUT+timedelta(hours=3)])
        with self.assertRaises(ValueError):evaluate(packet,clock=lambda:next(times))

    def test_real_isolated_worker(self):
        import sys
        import resource
        from time import monotonic
        from research_lab.pb_handoff import build_packet
        from research_lab.pb_worker import run_worker
        now=datetime.now(TZ)
        end=now.replace(hour=23,minute=59,second=59,microsecond=0)
        ko=min(now+timedelta(hours=3),end)
        if ko-now<timedelta(minutes=17):
            self.skipTest("same-day 15-minute window too close to midnight")
        shift=now.replace(hour=9,minute=0,second=0,microsecond=0)-CUT
        rows=[dict(r,timestamp=r["timestamp"]+shift.total_seconds()) for r in history()]
        selected=[{"fixture":target(timestamp=ko.timestamp()),
                   "market":"Under 2.5 Golos","r3":.66,"w1":.59,"rank":1}]
        packet=build_packet(rows,selected,league=39,season=2026,
                            cutoff=now,observed=now,captured=now)
        started=monotonic()
        result=run_worker(packet,sys.executable)
        self.assertEqual(result["input_sha256"],packet["sha256"])
        self.assertEqual(set(result["records"][0]["pb"]),set(MODELS))
        print("PB1 isolated synthetic worker wall seconds",round(monotonic()-started,3),
              "child peak RSS KiB (platform Linux)",resource.getrusage(resource.RUSAGE_CHILDREN).ru_maxrss,
              flush=True)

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
