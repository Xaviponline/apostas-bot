import json
import tempfile
import unittest
from contextlib import closing
from datetime import datetime,timedelta
from pathlib import Path
from unittest.mock import Mock,patch

from fonte_api_football_shadow import TZ
from api_football_recovery_auto_shadow import _connect
from api_football_xg_archive_shadow import _db as archive_db,VERSION as AVERSION
from api_football_xg_candidate_shadow import (
    DB_NAME,START,_db,_market,_history,candidate,collect,due,report)
from backups_locais import CopiasSeguranca
from main_competicoes import BotPremiumDiarioCompeticoes

NOW=datetime(2026,12,10,9,10,tzinfo=TZ)
CUTOFF=NOW-timedelta(minutes=2)
KO=NOW+timedelta(hours=8)
MARKET="Under 2.5 Golos"
W=_market(1.6,1.1,MARKET)
ROW=dict(id=999,day=NOW.date().isoformat(),liga=39,season=2026,home=1,away=2,
         ko=KO.timestamp(),captured=CUTOFF.timestamp(),market=MARKET,prob=.65,
         w_version="W1",w_capture=CUTOFF.timestamp(),w_probs=json.dumps({MARKET:W}),
         w_lh=1.6,w_la=1.1,state="pending")


class XG3Tests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name)
        self.r3=self.root/"af_r3_recovery_shadow.sqlite3"
        self.archive=self.root/"af_xg2_shadow.sqlite3"
        self.path=self.root/DB_NAME
        with closing(_connect(self.r3,True)) as db,db:
            db.execute("INSERT INTO runs VALUES(?,9,'complete')",(ROW["day"],))
            db.execute("""INSERT INTO predictions(id,day,liga,season,home,away,ko,captured,name,league,market,prob,rank)
                VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (999,ROW["day"],39,2026,1,2,ROW["ko"],ROW["captured"],"A vs B","League",MARKET,.65,1))
            db.execute("INSERT INTO weighted_w1 VALUES(?,?,?,?,?,?,?,?,?,?)",
                (999,"W1",ROW["captured"],ROW["w_probs"],1.6,1.1,100,60.,8.,8.))
        with closing(archive_db(self.archive,True)) as db,db:
            for i in range(1,49):
                observed=NOW-timedelta(hours=11)
                ko=NOW-timedelta(days=2+i%40)
                h,a=((1,3) if i%2 else (4,2))
                db.execute("INSERT INTO observations VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (observed.date().isoformat(),i,39,2026,h,a,ko.timestamp(),2,1,
                     observed.timestamp(),AVERSION,"xG bilateral",.75,1.6,"a"*64))

    def test_as_of_and_exact_matched_control(self):
        h=_history(self.archive,ROW)
        self.assertEqual(len(h),48)
        state,q=candidate(self.archive,ROW)
        self.assertEqual(state,"observada")
        self.assertEqual(q[4:7],(48,24,24))
        self.assertNotEqual(q[2],q[3])
        self.assertEqual(q[1],W)
        # Later revised version must not affect cutoff.
        with closing(archive_db(self.archive,True)) as db,db:
            db.execute("""INSERT INTO observations SELECT ?,fixture,league,season,home,away,ko,gh,ga,?,
                        parser,status,9.0,9.0,evidence_sha256 FROM observations WHERE fixture=1""",
                        (NOW.date().isoformat(),NOW.timestamp()))
        self.assertEqual(candidate(self.archive,ROW),(state,q))
        self.assertEqual(candidate(self.archive,dict(ROW,liga=40))[0],"histórico xG insuficiente")
        self.assertEqual(candidate(self.archive,dict(ROW,home=999))[0],"amostra de equipa insuficiente")
        self.assertEqual(candidate(self.archive,dict(ROW,w_capture=NOW.timestamp()))[0],"W1 não disponível")
        self.assertEqual(candidate(self.archive,dict(ROW,w_probs=json.dumps({MARKET:.99})))[0],"W1 inválido")

    def test_archive_missing_and_conflicting_prior_identity(self):
        self.assertEqual(candidate(self.root/"missing",ROW)[0],"histórico xG insuficiente")
        with closing(archive_db(self.archive,True)) as db,db:
            observed=NOW-timedelta(minutes=5)
            db.execute("""INSERT INTO observations SELECT ?,fixture,league,season,home,away,ko,gh+1,ga,?,
                        parser,'identidade/FT revista',NULL,NULL,evidence_sha256 FROM observations WHERE fixture=1""",
                        (observed.date().isoformat(),observed.timestamp()))
        self.assertEqual(len(_history(self.archive,ROW)),47)

    def test_prospective_capture_report_and_no_writes_to_sources(self):
        before=(self.r3.read_bytes(),self.archive.read_bytes())
        self.assertFalse(due(self.r3,self.path,START-timedelta(seconds=1)))
        self.assertTrue(due(self.r3,self.path,NOW))
        out=collect(self.r3,self.archive,self.path,NOW,lambda:NOW)
        self.assertIn("observada 1",out)
        self.assertIn("Zero pedidos",out)
        self.assertFalse(due(self.r3,self.path,NOW))
        self.assertIn("Sem jogos elegíveis",collect(self.r3,self.archive,self.path,NOW,lambda:NOW))
        self.assertEqual(before,(self.r3.read_bytes(),self.archive.read_bytes()))
        with closing(_db(self.path)) as db:
            q=db.execute("SELECT * FROM candidates").fetchone()
            self.assertEqual(q["cutoff"],ROW["captured"])
            self.assertEqual(q["observed"],NOW.timestamp())
            self.assertEqual(len(json.loads(q["evidence"])),48)
        self.assertIn("pendentes 1",report(self.r3,self.path,NOW))
        with closing(_connect(self.r3,True)) as db,db:
            db.execute("UPDATE predictions SET state='settled',gh=2,ga=0 WHERE id=999")
        final=report(self.r3,self.path,KO+timedelta(hours=4))
        self.assertIn("Finais pareados 1/200",final)
        self.assertIn("Brier:",final)
        self.assertIn("ainda não cumprido",final)
        self.assertIn(DB_NAME,CopiasSeguranca.FICHEIROS)

    def test_actual_capture_must_be_before_kickoff(self):
        self.assertIn("sem novas capturas",collect(self.r3,self.archive,self.path,NOW,lambda:KO))
        with closing(_db(self.path)) as db:
            self.assertEqual(db.execute("SELECT count(*) FROM candidates").fetchone()[0],0)

    def test_private_status(self):
        b=BotPremiumDiarioCompeticoes.__new__(BotPremiumDiarioCompeticoes)
        b.owner_id=45;b.chat_id=-100123;b.username=None
        b.enviar_mensagem=Mock()
        b._h_shadow_path=Mock(return_value=self.root/"h")
        b.processar_comando(-100123,"/api_football_xg3_status",user_id=45)
        b.enviar_mensagem.assert_not_called()
        b.processar_comando(45,"/api_football_xg3_status",user_id=45)
        self.assertIn("Ainda sem capturas",b.enviar_mensagem.call_args.args[1])
