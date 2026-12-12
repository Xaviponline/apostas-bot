import tempfile
import unittest
from contextlib import closing
from datetime import timedelta
from pathlib import Path
from unittest.mock import patch

from api_football_recovery_auto_shadow import _connect
from api_football_r3_calibration_readiness import (
    TRAIN_START,TRAIN_END,FIT_START,VALID_START,VALID_END,REVIEW)
from api_football_r3_calibration_shadow import (
    _db,_load_fit,collect,due,report,evaluate,ready,_bootstrap,_metrics)

class RC1Tests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.r3=Path(self.temp.name)/"r3"
        self.path=Path(self.temp.name)/"rc1"
        with closing(_connect(self.r3,True)) as db,db:
            for i in range(200):
                self.insert(db,i+1,TRAIN_START+timedelta(days=i%25),int(i%2==0),"settled")

    def insert(self,db,i,day,y=1,state="pending"):
        captured=day+timedelta(hours=9)
        ko=captured+timedelta(hours=5)
        gh,ga=(1,1) if y else (3,2)
        db.execute("""INSERT INTO predictions(id,day,liga,season,home,away,ko,captured,name,league,market,prob,rank,state,gh,ga)
                    VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                    (i,day.date().isoformat(),39,2026,1,2,ko.timestamp(),captured.timestamp(),
                    "A vs B","League","Under 3.5 Golos",.7,1,state,gh if state=="settled" else None,ga if state=="settled" else None))

    def test_fit_once_future_only_and_immutable_manifest(self):
        before=self.r3.read_bytes()
        self.assertFalse(due(self.r3,self.path,FIT_START-timedelta(seconds=1)))
        self.assertIn("Fora da janela",collect(self.r3,self.path,lambda:FIT_START-timedelta(seconds=1)))
        self.assertFalse(self.path.exists())
        self.assertTrue(due(self.r3,self.path,FIT_START))
        self.assertIn("Ajuste único congelado",collect(self.r3,self.path,lambda:FIT_START))
        f=_load_fit(self.path)
        self.assertLess(f["shift"],0)
        self.assertFalse(due(self.r3,self.path,FIT_START+timedelta(days=1)))
        self.assertIn("Sem novo ajuste",collect(self.r3,self.path,lambda:FIT_START+timedelta(days=1)))
        self.assertEqual(_load_fit(self.path),f)
        self.assertEqual(self.r3.read_bytes(),before)
        frozen=self.path.read_bytes()
        with patch("api_football_r3_calibration_shadow.fit_intercept",side_effect=AssertionError("no refit")):
            self.assertIn("Ajuste congelado",report(self.r3,self.path,FIT_START))
        self.assertEqual(self.path.read_bytes(),frozen)

    def test_missing_or_pending_training_and_expired_window(self):
        with closing(_connect(self.r3,True)) as db,db:
            self.insert(db,1000,TRAIN_START,state="pending")
        self.assertFalse(due(self.r3,self.path,FIT_START))
        self.assertIn("Sem novo ajuste",collect(self.r3,self.path,lambda:FIT_START))
        self.assertFalse(self.path.exists())
        with closing(_connect(self.r3,True)) as db,db:
            db.execute("DELETE FROM predictions WHERE id=1000")
        self.assertFalse(due(self.r3,self.path,VALID_START))
        self.assertIn("Sem ajuste congelado",collect(self.r3,self.path,lambda:VALID_START))
        self.assertIn("Janela encerrada sem ajuste",report(self.r3,self.path,VALID_START))
        self.assertFalse(self.path.exists())

    def test_capture_before_kickoff_and_no_backfill(self):
        collect(self.r3,self.path,lambda:FIT_START)
        f=_load_fit(self.path)
        day=VALID_START
        now=day+timedelta(hours=10)
        with closing(_connect(self.r3,True)) as db,db:
            self.insert(db,1001,day)
            db.execute("INSERT INTO runs VALUES(?,9,'complete')",(day.date().isoformat(),))
        before=self.r3.read_bytes()
        self.assertTrue(due(self.r3,self.path,now))
        self.assertIn("1/1",collect(self.r3,self.path,lambda:now))
        self.assertFalse(due(self.r3,self.path,now))
        self.assertEqual(self.r3.read_bytes(),before)
        with closing(_db(self.path)) as db:
            q=db.execute("SELECT * FROM candidates").fetchone()
            self.assertLess(q["prob"],.7)
            self.assertEqual(q["observed"],now.timestamp())
        with closing(_connect(self.r3,True)) as db,db:
            self.insert(db,1002,day)
            db.execute("UPDATE predictions SET state='settled',gh=1,ga=1 WHERE id=1001")
        later=day+timedelta(days=1)
        self.assertFalse(due(self.r3,self.path,later))
        c,rows=evaluate(self.r3,self.path,later,f)
        self.assertEqual(c["finais"],1)
        self.assertEqual(c["sem captura"],1)
        self.assertFalse(ready(c,REVIEW))
        self.assertIn("sem captura 1",report(self.r3,self.path,later))
        with closing(_connect(self.r3,True)) as db,db:
            db.execute("UPDATE predictions SET prob=.8 WHERE id=1001")
        c,_=evaluate(self.r3,self.path,later,f)
        self.assertEqual(c["inválidas"],1)
        self.assertEqual(c["finais"],0)

    def test_review_gate_and_bootstrap(self):
        from collections import Counter
        c=Counter({"finais":200,"dias":20})
        self.assertFalse(ready(c,REVIEW-timedelta(seconds=1)))
        self.assertTrue(ready(c,REVIEW))
        c["sem captura"]=1
        self.assertFalse(ready(c,REVIEW))
        rows=[((VALID_START+timedelta(days=i%20)).date().isoformat(),.7,.6,i%2) for i in range(200)]
        self.assertLess(_metrics(rows)[0][1],_metrics(rows)[0][0])
        self.assertEqual(_bootstrap(rows),_bootstrap(rows))

    def test_corrupt_manifest_fails_closed(self):
        collect(self.r3,self.path,lambda:FIT_START)
        with closing(_db(self.path,True)) as db,db:
            db.execute("UPDATE fit SET manifest='{}'")
        with self.assertRaises(ValueError):_load_fit(self.path)
