import json
import tempfile
import unittest
from contextlib import closing
from datetime import timedelta
from pathlib import Path
from unittest.mock import Mock, patch

from api_football_consensus_shadow import START, END, REVIEW, probabilities, report
from api_football_recovery_auto_shadow import _connect
from owner_menu_shadow import ACTIONS, COMMANDS, render
from main_competicoes import BotPremiumDiarioCompeticoes

M = "Under 2.5 Golos"


class ConsensusTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.path = self.root / "af_r3_recovery_shadow.sqlite3"
        self.now = START + timedelta(days=2)
        with closing(_connect(self.path, True)):
            pass

    def add(self, n, capture=None, version="W1", mismatch=False, probs=None,
            state="settled", gh=1, ga=0, companion=True, late=False):
        capture = capture or START + timedelta(hours=9)
        ko = capture + timedelta(hours=(-1 if late else 2))
        with closing(_connect(self.path, True)) as db, db:
            db.execute("""INSERT INTO predictions(id,day,liga,season,home,away,ko,captured,name,league,market,prob,rank,state,gh,ga)
                       VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                       (n,capture.date().isoformat(),39,2026,n,n+100,ko.timestamp(),
                        capture.timestamp(),f"H{n} vs A{n}","League",M,.6,n,state,gh,ga))
            if companion:
                db.execute("INSERT INTO weighted_w1 VALUES(?,?,?,?,?,?,?,?,?,?)",
                           (n,version,capture.timestamp()+int(mismatch),
                            probs if probs is not None else json.dumps({M:.8}),
                            1.,1.,30,20.,10.,10.))

    def test_exact_formula_and_frozen_pair(self):
        row = dict(day=START.date().isoformat(), captured=START.timestamp(),
                   ko=(START+timedelta(hours=2)).timestamp(), market=M, prob=.6,
                   w_version="W1", w_capture=START.timestamp(), w_probs=json.dumps({M:.8}))
        self.assertAlmostEqual(probabilities(row,self.now)[2],.7)
        for changes in (dict(w_capture=START.timestamp()+1),dict(w_version="other"),
                        dict(w_probs='{"Under 2.5 Golos": true}'),
                        dict(w_probs='{"Under 2.5 Golos": 0.7,"Under 2.5 Golos": 0.8}'),
                        dict(w_probs='{"Under 2.5 Golos": NaN}'),dict(w_probs="[]"),
                        dict(ko=START.timestamp()),dict(prob=1.1)):
            self.assertIsNone(probabilities(dict(row,**changes),self.now))

    def test_paired_metrics_and_no_write(self):
        self.add(1)
        self.add(2, gh=2,ga=2)
        self.add(3,state="pending",gh=None,ga=None)
        self.add(4,state="void",gh=None,ga=None)
        self.add(5,companion=False)
        self.add(6,mismatch=True)
        self.add(7,version="old")
        self.add(8,probs='{}')
        self.add(9,capture=START-timedelta(days=1)+timedelta(hours=9))
        self.add(10,capture=END+timedelta(hours=9))
        self.add(11,late=True)
        self.add(12,state="settled",gh=-1)
        before=self.path.read_bytes()
        result=report(self.path,self.now)
        self.assertIn("Pares válidos 5 | sem par válido 4 | fora da regra 1",result)
        self.assertIn("Finais 2/200",result)
        self.assertIn("pendentes 1 | anulados 1 | finais inválidos 1",result)
        self.assertIn("Brier: 0.260 / 0.340 / 0.290",result)
        self.assertIn("20.0 pp",result)
        self.assertNotIn("IC95",result)
        self.assertEqual(before,self.path.read_bytes())
        self.assertIn("CONSENSO CW1",render(self.root,"consensus",self.now))
        self.assertEqual(COMMANDS["/r3_consenso"],"consensus")
        self.assertEqual(ACTIONS["🧠 Consenso R3/W1"],"consensus")

    def test_no_future_result_or_backfill(self):
        self.add(1, capture=START+timedelta(hours=9))
        self.add(2, capture=START+timedelta(days=1,hours=9))
        self.assertIn("Finais 0/200",report(self.path,START+timedelta(hours=11)))
        self.assertIn("Pares válidos 0",report(self.path,START-timedelta(seconds=1)))
        self.assertIn("Finais 2/200",report(self.path,REVIEW))
        self.assertNotIn("IC95",report(self.path,REVIEW))

    def test_absence_and_private_owner(self):
        absent=self.root/"missing"
        self.assertIn("Ainda sem registos",report(absent,self.now))
        self.assertFalse(absent.exists())
        b=BotPremiumDiarioCompeticoes.__new__(BotPremiumDiarioCompeticoes)
        b.owner_id=b.chat_id=45
        b.username=None
        b.api=Mock()
        b.enviar_mensagem=Mock()
        b._h_shadow_path=Mock(return_value=self.root/"h")
        b.processar_comando(45,"/r3_consenso",user_id=44)
        b.processar_texto_menu(46,"🧠 Consenso R3/W1",45)
        b.enviar_mensagem.assert_not_called()
        with patch("owner_menu_shadow.render",return_value="local") as r:
            b.processar_comando(45,"/r3_consenso",user_id=45)
            self.assertEqual(r.call_args.args,(self.root,"consensus"))
            b.enviar_mensagem.assert_called_with(45,"local")
