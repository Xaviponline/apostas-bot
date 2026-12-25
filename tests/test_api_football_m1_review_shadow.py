import tempfile
import unittest
from collections import Counter
from contextlib import closing
from datetime import timedelta
from pathlib import Path
from unittest.mock import Mock,patch

from api_football_m1_review_shadow import analyse,report,ConflictIndex
from api_football_mapa_shadow import _db
from api_football_motor_shadow import _fixture
from api_football_r4_equivalences import pairs
from test_api_football_mapa_shadow import NOW,row,raw,op
from main_competicoes import BotPremiumDiarioCompeticoes

class M1ReviewTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name)
        self.path=self.root/"af_mapa_shadow.sqlite3"
        self.now=NOW+timedelta(days=5)
        with closing(_db(self.path,True)) as db,db:
            db.execute("INSERT INTO meta VALUES('version','M1')")
            for d in range(3):
                for i in range(2):
                    db.execute("INSERT INTO observations VALUES("+",".join("?" for _ in range(21))+")",
                               row(1+d*2+i,NOW+timedelta(days=d)))

    def rows(self):
        with closing(_db(self.path)) as db:
            return [dict(r) for r in db.execute("SELECT * FROM observations")]

    def test_strict_prior_review_and_readonly_pages(self):
        s=analyse(self.rows(),self.now)
        self.assertEqual(s["unique"],6)
        self.assertEqual(len(s["leagues"]),1)
        self.assertEqual(len(s["teams"]),2)
        self.assertEqual(len(s["conflicts"]),0)
        before=self.path.read_bytes()
        self.assertIn("ligas/contextos 1 | equipas 2",report(self.path,now=self.now))
        self.assertIn("Premier League",report(self.path,"leagues",1,self.now))
        self.assertIn("Home United",report(self.path,"teams",1,self.now))
        self.assertIn("Página sem registos",report(self.path,"teams",2,self.now))
        self.assertEqual(self.path.read_bytes(),before)
        self.assertFalse((self.root/"af_r3_recovery_shadow.sqlite3").exists())

    def test_prior_days_capture_kickoff_and_scope(self):
        rr=self.rows()
        self.assertEqual(analyse(rr,NOW+timedelta(days=3))["unique"],4)
        bad=[dict(r,op_ko=(self.now+timedelta(days=1)).isoformat()) for r in rr]
        self.assertEqual(analyse(bad,self.now)["unique"],0)
        bad=[dict(r,captured=self.now.isoformat()) for r in rr]
        self.assertEqual(analyse(bad,self.now)["unique"],0)
        bad=[dict(r,op_hname="Home United U19",af_hname="Home United U19") for r in rr]
        self.assertEqual(analyse(bad,self.now)["unique"],0)
        self.assertEqual(analyse(rr+[rr[0]],self.now)["unique"],6)
        self.assertFalse(analyse(rr[:5],self.now)["leagues"])

    def test_conflicts_veto_all_r4_paths_even_original(self):
        today=NOW+timedelta(days=5)
        j=_fixture(raw(99,today));i=op(99,today)
        target=(today+timedelta(days=1)).date()
        history=self.rows()
        with patch("api_football_r4_equivalences._history",return_value=history):
            self.assertIn(99,pairs([j],[i],today,target,Counter({99:1}),self.path))
        conflict=dict(history[0],af="777",op="other",op_home="different")
        idx=ConflictIndex(history+[conflict])
        self.assertEqual(idx.reason(j,i),"conflito M1 equipa")
        with patch("api_football_r4_equivalences._history",return_value=history+[conflict]):
            veto={}
            self.assertFalse(pairs([j],[i],today,target,Counter({99:1}),self.path,veto=veto))
            self.assertEqual(veto[99],"conflito M1 equipa")
        self.assertFalse(analyse(history+[conflict],self.now)["leagues"])
        different=dict(history[0],af="778",op="other2",op_liga="11")
        self.assertEqual(ConflictIndex(history+[different]).reason(j,i),"conflito M1 liga")
        different=dict(history[0],af="99",op="other3")
        self.assertEqual(ConflictIndex(history+[different]).reason(j,i),"conflito M1 evento")
        original=history[0]
        reversed_ids=dict(original,af_home=original["af_away"],af_away=original["af_home"],
                          op_home=original["op_away"],op_away=original["op_home"])
        self.assertTrue(any(x[0]=="identidade AF/OP" for x in ConflictIndex([original,reversed_ids]).conflicts()))

    def test_private_status_and_page_validation(self):
        b=BotPremiumDiarioCompeticoes.__new__(BotPremiumDiarioCompeticoes)
        b.owner_id=45;b.chat_id=-100123;b.username=None
        b.enviar_mensagem=Mock()
        b._h_shadow_path=Mock(return_value=self.root/"h")
        b.processar_comando(-100123,"/api_football_mapa_revisao",user_id=45)
        b.enviar_mensagem.assert_not_called()
        b.processar_comando(45,"/api_football_mapa_revisao equipas 1",user_id=45)
        self.assertIn("M1-R — REVISÃO",b.enviar_mensagem.call_args.args[1])
        b.processar_comando(45,"/api_football_mapa_revisao ligas -1",user_id=45)
        self.assertIn("Página inválida",b.enviar_mensagem.call_args.args[1])


    def test_opt_in_audit_preserves_decisions(self):
        rr=self.rows()
        rows=rr+[rr[0],dict(rr[0],captured=self.now.isoformat())]
        plain=analyse(rows,self.now)
        enriched=analyse(rows,self.now,include_audit=True)
        audit=enriched.pop("audit")
        self.assertEqual(plain,enriched)
        self.assertEqual(Counter(status for _,status in audit),
                         Counter(accepted=6,duplicate=1,invalid=1))
        conflict=dict(rr[0],af="777",op="other",op_home="different")
        self.assertTrue(any(status=="conflict" for _,status in
                            analyse(rr+[conflict],self.now,include_audit=True)["audit"]))
