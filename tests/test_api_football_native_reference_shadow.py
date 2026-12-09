import tempfile
import unittest
from contextlib import closing
from datetime import datetime,timedelta
from pathlib import Path
from unittest.mock import Mock,patch

from fonte_api_football_shadow import TZ
from api_football_recovery_auto_shadow import _connect
from api_football_native_reference_shadow import (
    DB_NAME,reference,collect,due,describe,report,_db)
from owner_menu_shadow import render
from backups_locais import CopiasSeguranca
from main_competicoes import BotPremiumDiarioCompeticoes

NOW=datetime(2026,12,9,16,tzinfo=TZ)
KO=(NOW+timedelta(hours=1)).timestamp()
ROW=dict(id=123,day=NOW.date().isoformat(),liga=39,season=2026,home=1,away=2,
         ko=KO,captured=NOW.timestamp()-3600,market="Under 3.5 Golos",state="pending")
def response(rows):
    return {"response":rows,"results":len(rows),"paging":{"current":1,"total":1}}

def bookmaker(i,name,price):
    return {"id":i,"name":name,"bets":[{"name":"Goals Over/Under",
                "values":[{"value":"Under 3.5","odd":price},{"value":"Over 3.5","odd":"2.2"}]}]}

def odds():
    return {"fixture":{"id":123,"date":datetime.fromtimestamp(KO,TZ).isoformat()},
            "league":{"id":39,"season":2026},"update":(NOW-timedelta(minutes=130)).isoformat(),
            "bookmakers":[bookmaker(7,"Betano","1.75"),bookmaker(9,"Bet365","1.51"),
                          bookmaker(2,"Pinnacle","1.85")]}

class NativeReferenceTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name)
        self.r3=self.root/"af_r3_recovery_shadow.sqlite3"
        self.path=self.root/DB_NAME
        with closing(_connect(self.r3,True)) as db,db:
            db.execute("INSERT INTO runs VALUES(?,9,'complete')",(ROW["day"],))
            db.execute("""INSERT INTO predictions(id,day,liga,season,home,away,ko,captured,name,league,market,prob,rank)
                VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (123,ROW["day"],39,2026,1,2,KO,ROW["captured"],"A vs B","League","Under 3.5 Golos",.65,1))

    def test_book_priority_not_highest_and_any_book_fallback(self):
        state,q=reference(response([odds()]),ROW,NOW.timestamp())
        self.assertEqual(state,"observada")
        self.assertEqual(q[-2:],("Bet365",1.51))
        data=odds()
        data["bookmakers"]=[bookmaker(12,"Other Book","1.60")]
        self.assertEqual(reference(response([data]),ROW,NOW.timestamp())[1][-2:],("Other Book",1.6))
        data["update"]=(NOW-timedelta(hours=7)).isoformat()
        self.assertIsNone(reference(response([data]),ROW,NOW.timestamp())[1])
        self.assertIsNone(reference(response([odds()]),dict(ROW,id=456),NOW.timestamp())[1])
        self.assertIsNone(reference(response([odds()]),ROW,KO)[1])

    @patch.dict("os.environ",{"API_FOOTBALL_KEY":"fake"})
    @patch("api_football_native_reference_shadow._pedir")
    def test_capture_isolated_claims_and_views(self,pedir):
        def fake(session,path,key,params=None):
            if path=="/status":
                return {"response":{"subscription":{"active":True,"plan":"Pro"},
                                     "requests":{"current":100,"limit_day":7500}}},None
            self.assertEqual(path,"/odds")
            self.assertEqual(params,{"fixture":123})
            return response([odds()]),None
        pedir.side_effect=fake
        before=self.r3.read_bytes()
        self.assertTrue(due(self.r3,self.path,NOW))
        out=collect(self.r3,self.path,NOW,Mock(),lambda:NOW)
        self.assertIn("Bet365 @1.51",out)
        self.assertIn("desatualizado",out)
        self.assertIn("Sem VALUE/CLV",out)
        self.assertEqual(pedir.call_count,2)
        self.assertFalse(due(self.r3,self.path,NOW))
        self.assertIn("Zero pedidos",collect(self.r3,self.path,NOW,Mock(),lambda:NOW))
        self.assertEqual(pedir.call_count,2)
        self.assertIn("Bet365 @1.51",render(self.root,"today",NOW))
        self.assertIn("Bet365 @1.51",render(self.root,"top",NOW))
        self.assertNotIn("Bet365",render(self.root,"value",NOW))
        self.assertIn("observada 1",report(self.path,NOW))
        self.assertEqual(before,self.r3.read_bytes())
        self.assertIn(DB_NAME,CopiasSeguranca.FICHEIROS)
        self.assertIsNone(describe(self.path,dict(ROW,market="Vitória Casa"),NOW))
        self.assertIsNone(describe(self.path,ROW,NOW+timedelta(hours=1)))

    @patch.dict("os.environ",{"API_FOOTBALL_KEY":"fake"})
    @patch("api_football_native_reference_shadow._pedir")
    def test_quota_and_failure_no_replay(self,pedir):
        pedir.return_value=({"response":{"subscription":{"active":True,"plan":"Pro"},
                                         "requests":{"current":7490,"limit_day":7500}}},None)
        self.assertIn("Zero pedidos de odds",collect(self.r3,self.path,NOW,Mock(),lambda:NOW))
        self.assertEqual(pedir.call_count,1)
        self.assertFalse(self.path.exists())
        pedir.side_effect=[
            ({"response":{"subscription":{"active":True,"plan":"Pro"},
                          "requests":{"current":100,"limit_day":7500}}},None),
            (None,"HTTP 500")]
        self.assertIn("falha de consulta",collect(self.r3,self.path,NOW,Mock(),lambda:NOW))
        self.assertFalse(due(self.r3,self.path,NOW))

    def test_private_status_and_no_legacy(self):
        b=BotPremiumDiarioCompeticoes.__new__(BotPremiumDiarioCompeticoes)
        b.owner_id=45;b.chat_id=-100123;b.username=None
        b.enviar_mensagem=Mock()
        b._h_shadow_path=Mock(return_value=self.root/"h")
        b._iniciar_af_shadow=Mock()
        b.processar_comando(-100123,"/api_football_referencias_status",user_id=45)
        b.enviar_mensagem.assert_not_called()
        b.processar_comando(45,"/api_football_referencias_status",user_id=45)
        self.assertIn("Ainda sem recolhas",b.enviar_mensagem.call_args.args[1])
        b._legacy_auto=True
        b._nr1_auto_se_devido()
        b._iniciar_af_shadow.assert_not_called()
