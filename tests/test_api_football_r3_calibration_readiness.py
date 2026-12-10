import json
import tempfile
import unittest
from contextlib import closing
from datetime import timedelta
from pathlib import Path
from unittest.mock import Mock,patch

from api_football_recovery_auto_shadow import _connect
from api_football_r3_comparison_shadow import report as comparison
from api_football_r3_calibration_readiness import (
    TRAIN_START,TRAIN_END,FIT_START,VALID_START,MIN_FINAL,MAX_SHIFT,
    sample,gate,report,fit_intercept,apply)
from main_competicoes import BotPremiumDiarioCompeticoes

MARKET="Under 3.5 Golos"

class CalibrationReadinessTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name)
        self.path=self.root/"af_r3_recovery_shadow.sqlite3"
        with closing(_connect(self.path,True)):
            pass

    def add(self,i,day,p=.7,y=1,state="settled",w=None,wshift=0):
        captured=day+timedelta(hours=9)
        ko=captured+timedelta(hours=5)
        gh,ga=(1,1) if y else (3,2)
        with closing(_connect(self.path,True)) as db,db:
            db.execute("""INSERT INTO predictions(id,day,liga,season,home,away,ko,captured,name,league,market,prob,rank,state,gh,ga)
                       VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                       (i,day.date().isoformat(),39,2026,1,2,ko.timestamp(),captured.timestamp(),
                        "A vs B","League",MARKET,p,i,state,gh,ga))
            if w is not None:
                db.execute("INSERT INTO weighted_w1 VALUES(?,?,?,?,?,?,?,?,?,?)",
                           (i,"W1",captured.timestamp()+wshift,w,1.4,1.1,100,60.,8.,8.))

    def test_missing_pair_reasons_and_unchanged_scores(self):
        day=TRAIN_START
        self.add(1,day,w=json.dumps({MARKET:.8}))
        self.add(2,day)
        self.add(3,day,w=json.dumps({MARKET:.8}),wshift=1)
        self.add(4,day,w='{"Under 3.5 Golos":0.8,"Under 3.5 Golos":0.7}')
        self.add(5,day,w='{}')
        self.add(6,day,w=json.dumps({MARKET:1.2}))
        old=self.path.read_bytes()
        out=comparison(self.path,day+timedelta(days=1))
        self.assertIn("pares válidos 1 | liquidadas sem par válido 5",out)
        for reason in ("sem registo W1: 1","captura W1 diferente: 1","JSON W1 inválido/duplicado: 1",
                       "mercado ausente W1: 1","probabilidade W1 inválida: 1","1/6 pares"):
            self.assertIn(reason,out)
        self.assertEqual(self.path.read_bytes(),old)

    def test_training_gate_time_sample_and_no_fit_on_query(self):
        for i in range(200):
            self.add(i+1,TRAIN_START+timedelta(days=i%25),y=int(i%2==0))
        self.add(1001,TRAIN_START-timedelta(days=1))
        self.add(1002,TRAIN_END)
        c,rows=sample(self.path,FIT_START)
        self.assertEqual(c["finais"],200)
        self.assertEqual(c["dias"],25)
        self.assertEqual(len(rows),200)
        self.assertFalse(gate(c,FIT_START-timedelta(seconds=1)))
        self.assertTrue(gate(c,FIT_START))
        self.assertFalse(gate(c,VALID_START))
        old=self.path.read_bytes()
        with patch("api_football_r3_calibration_readiness.fit_intercept",side_effect=AssertionError("never fit")):
            self.assertIn("Gate de treino cumprido neste instante",report(self.path,FIT_START))
        self.assertEqual(self.path.read_bytes(),old)
        self.add(1003,TRAIN_START,state="pending")
        c,_=sample(self.path,FIT_START)
        self.assertFalse(gate(c,FIT_START))
        self.assertIn("pendentes 1",report(self.path,FIT_START))

    def test_prototype_direction_bound_and_minimum(self):
        rows=[(.7,int(i<100)) for i in range(MIN_FINAL)]
        b=fit_intercept(rows)
        self.assertLess(b,0)
        self.assertGreaterEqual(b,-MAX_SHIFT)
        self.assertLess(apply(.7,b),.7)
        self.assertAlmostEqual(fit_intercept([(.5,i%2) for i in range(MIN_FINAL)]),0.,places=12)
        with self.assertRaises(ValueError):fit_intercept(rows[:18])
        with self.assertRaises(ValueError):fit_intercept([(.7,1)]*MIN_FINAL)
        with self.assertRaises(ValueError):apply(.7,.6)

    def test_private_status(self):
        b=BotPremiumDiarioCompeticoes.__new__(BotPremiumDiarioCompeticoes)
        b.owner_id=45;b.chat_id=-100123;b.username=None
        b.enviar_mensagem=Mock()
        b._h_shadow_path=Mock(return_value=self.root/"h")
        b.processar_comando(-100123,"/r3_calibracao",user_id=45)
        self.assertIn("painel pessoal é privado",b.enviar_mensagem.call_args.args[1])
        b.processar_comando(45,"/r3_calibracao",user_id=45)
        self.assertIn("PRONTIDÃO DA CALIBRAÇÃO",b.enviar_mensagem.call_args.args[1])
