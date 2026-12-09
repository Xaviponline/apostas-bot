import json
import tempfile
import unittest
from contextlib import closing
from datetime import datetime,timedelta
from pathlib import Path
from unittest.mock import Mock,patch

from fonte_api_football_shadow import TZ
from api_football_direct_odds_shadow import audit,inspect,_catalog,MAX_CALLS
from api_football_painel_shadow import _db
from main_competicoes import BotPremiumDiarioCompeticoes

NOW=datetime(2026,12,9,10,tzinfo=TZ)
KO=(NOW+timedelta(hours=5)).timestamp()
ROW={"id":123,"liga":39,"season":2026,"ko":KO,"market":"Under 3.5 Golos"}

def response(rows):
    return {"response":rows,"results":len(rows),"paging":{"current":1,"total":1}}

def odds():
    return {"fixture":{"id":123,"date":datetime.fromtimestamp(KO,TZ).isoformat()},
            "league":{"id":39,"season":2026},"update":(NOW-timedelta(minutes=50)).isoformat(),
            "bookmakers":[{"id":7,"name":"Betano","bets":[{"name":"Goals Over/Under",
                "values":[{"value":"Under 3.5","odd":"1.55"},{"value":"Under 2.5","odd":"2.2"}]}]}]}


class DirectOddsTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name)
        self.path=self.root/"af_p1_shadow.sqlite3"
        with closing(_db(self.path)) as db,db:
            db.execute("INSERT INTO p1(day,created,panel) VALUES(?,?,?)",
                       (NOW.date().isoformat(),NOW.isoformat(),json.dumps([dict(ROW,market=1,captured=NOW.timestamp()-3600)])))

    def test_exact_native_identity_market_and_timestamp(self):
        state,books,age=inspect(response([odds()]),ROW,{7:"Betano"},NOW.timestamp())
        self.assertEqual((state,books,age),("mercado identificado",{7:"Betano"},3000))
        self.assertFalse(inspect(response([odds()]),dict(ROW,id=456),{7:"Betano"},NOW.timestamp())[1])
        self.assertFalse(inspect(response([odds()]),ROW,{7:"Betano PT"},NOW.timestamp())[1])
        self.assertFalse(inspect(response([odds()]),ROW,{7:"Betano"},KO)[1])
        raw=odds()
        raw["bookmakers"][0]["bets"][0]["values"].pop(0)
        self.assertFalse(inspect(response([raw]),ROW,{7:"Betano"},NOW.timestamp())[1])
        raw=odds()
        raw["bookmakers"][0]["bets"][0]["values"]*=2
        self.assertFalse(inspect(response([raw]),ROW,{7:"Betano"},NOW.timestamp())[1])
        raw=odds()
        raw["update"]=(NOW+timedelta(minutes=1)).isoformat()
        self.assertIsNone(inspect(response([raw]),ROW,{7:"Betano"},NOW.timestamp())[2])
        self.assertIsNone(_catalog(response([{"id":7,"name":"Betano"},{"id":8,"name":"Betano"}])))

    @patch.dict("os.environ",{"API_FOOTBALL_KEY":"fake"})
    @patch("api_football_direct_odds_shadow._pedir")
    def test_panel_coverage_without_price_output_or_writes(self,pedir):
        def fake(session,path,key,params=None):
            if path=="/status":
                return {"response":{"subscription":{"active":True,"plan":"Pro"},"requests":{"current":10,"limit_day":7500}}},None
            if path=="/odds/bookmakers":
                return response([{"id":7,"name":"Betano"},{"id":9,"name":"Pinnacle"}]),None
            self.assertEqual(path,"/odds")
            self.assertEqual(params,{"fixture":123})
            return response([odds()]),None
        pedir.side_effect=fake
        before=self.path.read_bytes()
        out=audit(self.path,NOW,Mock(),lambda:NOW)
        self.assertIn("Betano: 1/1 | 1/1",out)
        self.assertIn("Pinnacle: 0/1 | 0/1",out)
        self.assertIn("mercado em ≥1 casa 1",out)
        self.assertNotIn("1.55",out)
        self.assertEqual(pedir.call_count,3)
        self.assertEqual(before,self.path.read_bytes())

    @patch.dict("os.environ",{"API_FOOTBALL_KEY":"fake"})
    @patch("api_football_direct_odds_shadow._pedir")
    def test_reserve_and_absent_panel(self,pedir):
        pedir.return_value=({"response":{"subscription":{"active":True,"plan":"Pro"},
                                         "requests":{"current":7490,"limit_day":7500}}},None)
        self.assertIn("Zero pedidos pagos",audit(self.path,NOW,Mock(),lambda:NOW))
        self.assertEqual(pedir.call_count,1)
        self.assertEqual(MAX_CALLS,21)

    @patch.dict("os.environ",{"API_FOOTBALL_KEY":"fake"})
    @patch("api_football_direct_odds_shadow._pedir")
    def test_duplicate_catalogue_does_not_hide_native_coverage(self,pedir):
        pedir.side_effect=[
            ({"response":{"subscription":{"active":True,"plan":"Pro"},
                          "requests":{"current":10,"limit_day":7500}}},None),
            (response([{"id":7,"name":"Betano"},{"id":8,"name":"Betano"}]),None),
            (response([odds()]),None)]
        out=audit(self.path,NOW,Mock(),lambda:NOW)
        self.assertIn("Catálogo não validado: nome duplicado",out)
        self.assertIn("nomes locais não validados",out)
        self.assertIn("Betano: 1/1 | 1/1",out)
        self.assertIn("IDs locais observados 1",out)
        self.assertNotIn("1.55",out)
        self.assertEqual(pedir.call_count,3)

    @patch.dict("os.environ",{"API_FOOTBALL_KEY":"fake"})
    @patch("api_football_direct_odds_shadow._pedir")
    def test_catalogue_access_error_stops_before_odds(self,pedir):
        pedir.side_effect=[
            ({"response":{"subscription":{"active":True,"plan":"Pro"},
                          "requests":{"current":10,"limit_day":7500}}},None),
            (None,"HTTP 403")]
        self.assertIn("zero pedidos de odds",audit(self.path,NOW,Mock(),lambda:NOW))
        self.assertEqual(pedir.call_count,2)

    def test_empty_odds_zero_pages_and_ambiguous_local_identity(self):
        empty={"response":[],"results":0,"paging":{"current":1,"total":0}}
        self.assertEqual(inspect(empty,ROW,None,NOW.timestamp())[0],"sem odds devolvidas")
        raw=odds()
        raw["bookmakers"]*=2
        self.assertFalse(inspect(response([raw]),ROW,None,NOW.timestamp())[1])
        self.assertEqual(inspect(response([odds()]),ROW,None,NOW.timestamp())[1],{7:"Betano"})
        self.assertFalse(inspect(response([odds()]),dict(ROW,id=456),None,NOW.timestamp())[1])

    def test_private_command(self):
        b=BotPremiumDiarioCompeticoes.__new__(BotPremiumDiarioCompeticoes)
        b.owner_id=45;b.chat_id=-100123;b.username=None
        b.enviar_mensagem=Mock()
        b._h_shadow_path=Mock(return_value=self.root/"h")
        b._iniciar_af_shadow=Mock()
        b.processar_comando(-100123,"/api_football_odds_directas",user_id=45)
        b._iniciar_af_shadow.assert_not_called()
        b.processar_comando(45,"/api_football_odds_directas",user_id=45)
        b._iniciar_af_shadow.assert_called_once()
