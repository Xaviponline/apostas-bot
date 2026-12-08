import copy
import unittest
from datetime import datetime, timedelta
from unittest.mock import patch, Mock

from fonte_api_football_shadow import TZ
from api_football_motor_shadow import _fixture, _fulltime
from api_football_xg_coverage_shadow import audit, extract_xg, LEAGUES
from main_competicoes import BotPremiumDiarioCompeticoes

NOW = datetime(2026, 12, 8, 19, tzinfo=TZ)

def raw_fixture(league, i):
    return {"fixture":{"id":league*100+i,"date":(NOW-timedelta(days=i+1)).isoformat(),
                       "status":{"short":"FT"}},
            "league":{"id":league,"season":2026,"name":"League","country":"Country"},
            "teams":{"home":{"id":league*10+1,"name":"Home"},
                     "away":{"id":league*10+2,"name":"Away"}},
            "score":{"fulltime":{"home":1,"away":0}},
            "statistics":[{"team":{"id":league*10+1},"statistics":[{"type":"expected_goals","value":"1.20"}]},
                          {"team":{"id":league*10+2},"statistics":[{"type":"expected_goals","value":0}]}]}

def response(rows):
    return {"response":rows,"results":len(rows),"paging":{"current":1,"total":1}}

class XGTests(unittest.TestCase):
    def test_strict_identity_and_values(self):
        raw=raw_fixture(39,1)
        expected=_fulltime(_fixture(raw),NOW)
        self.assertEqual(extract_xg(raw,expected,NOW),("xG bilateral",(1.2,0.0)))
        for v in (None,True,"NaN","-1",21,"1,2"):
            changed=copy.deepcopy(raw)
            changed["statistics"][0]["statistics"][0]["value"]=v
            self.assertIsNone(extract_xg(changed,expected,NOW)[1])
        changed=copy.deepcopy(raw)
        changed["statistics"][0]["statistics"]*=2
        self.assertEqual(extract_xg(changed,expected,NOW)[0],"xG duplicado")
        changed=copy.deepcopy(raw)
        changed["teams"]["home"]["id"]=1
        self.assertEqual(extract_xg(changed,expected,NOW)[0],"identidade/FT divergente")
        changed=copy.deepcopy(raw)
        changed["statistics"].pop()
        self.assertEqual(extract_xg(changed,expected,NOW)[0],"xG incompleto")

    @patch.dict("os.environ",{"API_FOOTBALL_KEY":"fake"})
    @patch("api_football_xg_coverage_shadow._pedir")
    def test_batch_cap_and_missing_count(self,pedir):
        all_rows={}
        def fake(session,path,key,params=None):
            if path=="/status":
                return {"response":{"subscription":{"active":True},"requests":{"current":10,"limit_day":7500}}},None
            if "league" in params:
                rows=[raw_fixture(params["league"],i) for i in range(1,5)]
                all_rows.update({r["fixture"]["id"]:r for r in rows})
                return response(rows),None
            ids=list(map(int,params["ids"].split("-")))
            self.assertEqual(len(ids),18)
            rows=[all_rows[i] for i in ids[1:]]
            return response(rows),None
        pedir.side_effect=fake
        out=audit(NOW,Mock())
        self.assertIn("TOTAL: 17/18",out)
        self.assertIn("jogo omitido",out)
        self.assertIn("7/7 pedidos",out)
        self.assertEqual(pedir.call_count,8)

    @patch.dict("os.environ",{"API_FOOTBALL_KEY":"fake"})
    @patch("api_football_xg_coverage_shadow._pedir")
    def test_quota_block(self,pedir):
        pedir.return_value=({"response":{"subscription":{"active":True},"requests":{"current":7490,"limit_day":7500}}},None)
        self.assertIn("Zero pedidos",audit(NOW,Mock()))
        self.assertEqual(pedir.call_count,1)

    def test_private_command(self):
        b=BotPremiumDiarioCompeticoes.__new__(BotPremiumDiarioCompeticoes)
        b.owner_id=b.chat_id=45
        b.username=None
        b.enviar_mensagem=Mock()
        b._iniciar_af_shadow=Mock()
        b.processar_comando(45,"/api_football_xg_shadow",user_id=44)
        b.processar_comando(46,"/api_football_xg_shadow",user_id=45)
        b._iniciar_af_shadow.assert_not_called()
        b.processar_comando(45,"/api_football_xg_shadow",user_id=45)
        b._iniciar_af_shadow.assert_called_once()
