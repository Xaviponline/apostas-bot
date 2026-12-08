import tempfile
import unittest
from contextlib import closing
from datetime import datetime,timedelta
from pathlib import Path
from unittest.mock import Mock,patch

from fonte_api_football_shadow import TZ
from api_football_xg_archive_shadow import (
    DB_NAME,LEAGUES,MAX_CALLS,_db,_catalogue,collect,due,report)
from backups_locais import CopiasSeguranca
from main_competicoes import BotPremiumDiarioCompeticoes

NOW=datetime(2026,12,9,22,10,tzinfo=TZ)

def response(rows):
    return {"response":rows,"results":len(rows),"paging":{"current":1,"total":1}}

def fixture(league,i,now=NOW):
    return {"fixture":{"id":league*10000+i,"date":(now-timedelta(days=2+i%60)).isoformat(),
                       "status":{"short":"FT"}},
            "league":{"id":league,"season":2026,"name":"League","country":"Country"},
            "teams":{"home":{"id":league*100+1,"name":"Home"},
                     "away":{"id":league*100+2,"name":"Away"}},
            "score":{"fulltime":{"home":1,"away":0}},
            "statistics":[{"team":{"id":league*100+1},"statistics":[{"type":"expected_goals","value":"1.20"}]},
                          {"team":{"id":league*100+2},"statistics":[{"type":"expected_goals","value":0}]}]}


class ArchiveTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name)
        self.path=self.root/DB_NAME
        self.catalogues={l:[fixture(l,i) for i in range(1,61)] for l in LEAGUES}
        self.details={r["fixture"]["id"]:r for rows in self.catalogues.values() for r in rows}

    def fake(self,session,path,key,params=None):
        if path=="/status":
            return {"response":{"subscription":{"active":True,"plan":"Pro"},
                                "requests":{"current":10,"limit_day":7500}}},None
        if "league" in params:
            return response(self.catalogues[params["league"]]),None
        ids=[int(x) for x in params["ids"].split("-")]
        self.assertLessEqual(len(ids),20)
        return response([self.details[i] for i in ids]),None

    @patch.dict("os.environ",{"API_FOOTBALL_KEY":"fake"})
    @patch("api_football_xg_archive_shadow._pedir")
    def test_quota_cap_claim_actual_time_and_readonly(self,pedir):
        pedir.side_effect=self.fake
        self.assertTrue(due(self.path,NOW))
        self.assertFalse(due(self.path,NOW-timedelta(hours=1)))
        out=collect(self.path,NOW,Mock(),lambda:NOW)
        self.assertIn("xG bilateral 280",out)
        self.assertIn("Pedidos 20/20 | estado complete",out)
        self.assertEqual(pedir.call_count,MAX_CALLS+1)
        self.assertFalse(due(self.path,NOW))
        self.assertIn("Zero novos pedidos",collect(self.path,NOW,Mock(),lambda:NOW))
        self.assertEqual(pedir.call_count,MAX_CALLS+1)
        with closing(_db(self.path)) as db:
            rows=db.execute("SELECT * FROM observations").fetchall()
            self.assertEqual(len(rows),280)
            self.assertEqual({r["league"] for r in rows},set(LEAGUES))
            self.assertTrue(all(r["observed"]==NOW.timestamp() and r["observed"]>r["ko"]
                                and len(r["evidence_sha256"])==64 and r["xga"]==0 for r in rows))
        before=self.path.read_bytes()
        self.assertIn("Última ronda",report(self.path))
        self.assertEqual(before,self.path.read_bytes())
        self.assertIn(DB_NAME,CopiasSeguranca.FICHEIROS)

    @patch.dict("os.environ",{"API_FOOTBALL_KEY":"fake"})
    @patch("api_football_xg_archive_shadow._pedir")
    def test_revisions_append_and_no_immediate_repeat(self,pedir):
        self.catalogues={l:[fixture(l,1)] for l in LEAGUES}
        self.details={r["fixture"]["id"]:r for rows in self.catalogues.values() for r in rows}
        pedir.side_effect=self.fake
        self.assertIn("xG bilateral 6",collect(self.path,NOW,Mock(),lambda:NOW))
        day2=NOW+timedelta(days=1)
        self.assertIn("Alvo 0",collect(self.path,day2,Mock(),lambda:day2))
        day15=NOW+timedelta(days=14)
        item=next(iter(self.details.values()))
        item["statistics"][0]["statistics"][0]["value"]="1.50"
        self.assertIn("xG bilateral 6",collect(self.path,day15,Mock(),lambda:day15))
        with closing(_db(self.path)) as db:
            v=db.execute("SELECT xgh,observed FROM observations WHERE fixture=? ORDER BY observed",
                         (item["fixture"]["id"],)).fetchall()
            self.assertEqual([r["xgh"] for r in v],[1.2,1.5])
            self.assertEqual([r["observed"] for r in v],[NOW.timestamp(),day15.timestamp()])

    @patch.dict("os.environ",{"API_FOOTBALL_KEY":"fake"})
    @patch("api_football_xg_archive_shadow._pedir")
    def test_low_quota_and_failure_state(self,pedir):
        pedir.return_value=({"response":{"subscription":{"active":True,"plan":"Pro"},
                                         "requests":{"current":7390,"limit_day":7500}}},None)
        self.assertIn("zero pedidos pagos",collect(self.path,NOW,Mock(),lambda:NOW))
        self.assertEqual(pedir.call_count,1)
        self.assertFalse(due(self.path,NOW))
        day2=NOW+timedelta(days=1)
        def fail(session,path,key,params=None):
            if params and "ids" in params:
                return None,"HTTP 500"
            return self.fake(session,path,key,params)
        pedir.side_effect=fail
        self.assertIn("estado partial",collect(self.path,day2,Mock(),lambda:day2))
        self.assertIn("falha de lote",report(self.path))

    def test_catalogue_duplicate_and_wrong_league(self):
        a=fixture(39,1)
        self.assertEqual(_catalogue(response([a,a]),39,NOW),[])
        self.assertIsNone(_catalogue(response([a]),40,NOW))

    def test_private_status_and_low_priority_scheduler(self):
        b=BotPremiumDiarioCompeticoes.__new__(BotPremiumDiarioCompeticoes)
        b.owner_id=45;b.chat_id=-100123;b.username=None;b._legacy_auto=False
        b.enviar_mensagem=Mock()
        b._h_shadow_path=Mock(return_value=self.root/"h")
        b._iniciar_af_shadow=Mock()
        b._af_shadow_ocupado=Mock(return_value=False)
        b.processar_comando(-100123,"/api_football_xg2_status",user_id=45)
        b.enviar_mensagem.assert_not_called()
        b.processar_comando(45,"/api_football_xg2_status",user_id=45)
        self.assertIn("Ainda sem recolhas",b.enviar_mensagem.call_args.args[1])
        self.assertFalse(self.path.exists())
        with patch("main_competicoes.datetime") as dt,patch("api_football_recovery_auto_shadow.round_complete") as complete:
            dt.now.return_value=NOW
            complete.return_value=False
            b._xg2_auto_se_devido()
            b._iniciar_af_shadow.assert_not_called()
            b._xg2_next_check=0
            complete.return_value=True
            b._af_shadow_ocupado.return_value=True
            b._xg2_auto_se_devido()
            b._iniciar_af_shadow.assert_not_called()
            b._af_shadow_ocupado.return_value=False
            b._xg2_auto_se_devido()
            self.assertEqual(b._iniciar_af_shadow.call_args.args[0],45)
