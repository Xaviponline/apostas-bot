import tempfile
import unittest
from contextlib import closing
from datetime import datetime,timedelta
from pathlib import Path
from unittest.mock import Mock,patch

from fonte_api_football_shadow import TZ
from api_football_recovery_auto_shadow import _connect
from api_football_recovery_odds_shadow import _db
from api_football_m1_r4_review import inspect,report
from main_competicoes import BotPremiumDiarioCompeticoes

NOW=datetime(2026,12,18,9,tzinfo=TZ)
DAY=(NOW.date()-timedelta(days=1)).isoformat()

class TargetedReviewTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name)
        self.r3=self.root/"af_r3_recovery_shadow.sqlite3"
        self.q=self.root/"af_r4_quotes_shadow.sqlite3"
        self.n=self.root/"af_r4_near_shadow.sqlite3"
        with closing(_connect(self.r3,True)) as db,db:
            for i,l,h,a in ((1,39,1,2),(2,39,1,3),(3,39,4,5),(4,40,1,2),(5,39,1,2)):
                db.execute("INSERT INTO predictions(id,day,liga,season,home,away,ko,captured,name,league,market,prob,rank) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
                           (i,DAY,l,2026,h,a,NOW.timestamp()-30000,NOW.timestamp()-40000,
                            "Home vs Away","League","Under 2.5 Golos",.6,i))
        with closing(_db(self.q)) as db,db:
            for i in (1,2,3,4,99):
                db.execute("INSERT INTO identity_diagnostics VALUES(?,?,?,?)",(i,DAY,"pista","detail"))
        with closing(_db(self.n)) as db,db:
            db.execute("INSERT INTO identity_diagnostics VALUES(?,?,?,?)",(1,DAY,"contexto","detail"))
        self.review={"leagues":[(("39","10","senior"),None)],
                     "teams":[(("39","10","senior","1","101"),3,3,"a","a"),
                              (("39","10","senior","2","102"),3,3,"b","b")]}
    def test_exact_ids_scopes_dedup_and_no_writes(self):
        before={p:p.read_bytes() for p in (self.r3,self.q,self.n)}
        with patch("api_football_m1_r4_review._history",return_value=[]),patch(
            "api_football_m1_r4_review.analyse",return_value=self.review):
            s=inspect(self.root,NOW)
            self.assertEqual(s["sources"],2)
            self.assertEqual(s["missing"],1)
            self.assertEqual([(x[0]["id"],x[2]) for x in s["results"]],
                             [(1,"both"),(2,"one_or_separate"),(3,"league_only"),(4,"none")])
            self.assertEqual(s["results"][0][1],["contexto","pista"])
            self.assertIn("duas equipas no mesmo contexto: 1",report(self.root,now=NOW))
        self.assertEqual(before,{p:p.read_bytes() for p in before})
    def test_missing_and_private_command(self):
        with patch("api_football_m1_r4_review._history",return_value=None):
            self.assertIn("indisponível",report(self.root,now=NOW))
        b=BotPremiumDiarioCompeticoes.__new__(BotPremiumDiarioCompeticoes)
        b.owner_id=45;b.chat_id=-100123;b.username=None
        b.enviar_mensagem=Mock()
        b._h_shadow_path=Mock(return_value=self.root/"h")
        with patch("api_football_m1_r4_review.report",return_value="local") as run:
            b.processar_comando(-100123,"/api_football_mapa_r4",user_id=45)
            run.assert_not_called()
            b.processar_comando(45,"/api_football_mapa_r4 1",user_id=45)
            run.assert_called_once_with(self.root,1)
            b.processar_comando(45,"/api_football_mapa_r4 0",user_id=45)
            self.assertIn("Formato:",b.enviar_mensagem.call_args.args[1])
