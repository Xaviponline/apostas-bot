"""The historical API-Football audit is manual, bounded, and never modifies picks."""
import os
import unittest
from datetime import datetime
from unittest.mock import Mock,patch
from zoneinfo import ZoneInfo
from api_football_historicos_shadow import (
    _placar_fim_regulamentar,relatorio_historicos_api_football,LIGAS_AMOSTRA
)
from main_competicoes import BotPremiumDiarioCompeticoes


NOW=datetime(2026,12,3,14,tzinfo=ZoneInfo("Europe/Lisbon"))

def res(data,status=200):
    r=Mock(status_code=status)
    r.json.return_value=data
    return r

def plan(used=3,limit=100,active=True,tier="Pro"):
    return {"errors":[],"response":{
        "subscription":{"active":active,"plan":tier},
        "requests":{"current":used,"limit_day":limit},
    }}

def fixture(liga_id,league_season=2026,estado="FT",placar=(2,1),id=987):
    return {
        "fixture":{"id":id,"date":"2026-11-30T20:00:00+00:00",
                   "status":{"short":estado}},
        "league":{"id":liga_id,"season":league_season},
        "teams":{"home":{"id":101,"name":"Casa"},"away":{"id":102,"name":"Fora"}},
        "score":{"fulltime":{"home":placar[0],"away":placar[1]}},
    }

class ApiFootballHistoricosTests(unittest.TestCase):
    def setUp(self):
        env=patch.dict(os.environ,{"API_FOOTBALL_KEY":"never-show-this-cc33"})
        env.start()
        self.addCleanup(env.stop)
        self.sess=Mock()

    def test_strict_ft_90_minutes_only(self):
        f=fixture(39)
        self.assertEqual(_placar_fim_regulamentar(f,39,2026,NOW),(987,101,102))
        for change in (
            lambda x:x["fixture"]["status"].update(short="AET"),
            lambda x:x["fixture"]["status"].update(short="PEN"),
            lambda x:x["fixture"]["status"].update(short="NS"),
            lambda x:x["score"]["fulltime"].update(home=None),
            lambda x:x["fixture"].update(date="2026-12-24T20:00:00+00:00"),
            lambda x:x["league"].update(id=40),
            lambda x:x["teams"]["away"].update(id=101),
            lambda x:x["fixture"].update(id=None),
        ):
            import copy
            altered=copy.deepcopy(f)
            change(altered)
            self.assertIsNone(_placar_fim_regulamentar(altered,39,2026,NOW))

    def test_valid_history_for_five_leagues_bounded_to_five_calls(self):
        responses=[res(plan())]
        for lid,_ in LIGAS_AMOSTRA:
            responses.append(res({"errors":[],"response":[
                fixture(lid,id=1),fixture(lid,estado="AET",id=2),
                fixture(lid,estado="PEN",id=3),
                fixture(lid,estado="FT",placar=(None,2),id=4),
                fixture(lid,id=1),
            ],"results":5}))
        self.sess.get.side_effect=responses
        s=relatorio_historicos_api_football(agora=NOW,sessao=self.sess)
        self.assertEqual(self.sess.get.call_count,6)
        self.assertIn("1/5 FT com placar 90'",s)
        self.assertIn("apos_90 2",s)
        self.assertIn("FT_incompleto 1",s)
        self.assertIn("duplicados 1",s)
        self.assertIn("máximo 5 chamadas",s)
        self.assertNotIn("never-show-this-cc33",s)
        for j,(lid,name) in enumerate(LIGAS_AMOSTRA,start=1):
            args,kwargs=self.sess.get.call_args_list[j]
            self.assertTrue(args[0].endswith("/fixtures"))
            self.assertEqual(kwargs["params"],{"league":lid,"season":2026,"last":99})
        self.assertIn("IDs API-Football e ESPN",s)

    def test_free_plan_current_season_stops_without_spending_history_calls(self):
        self.sess.get.return_value=res(plan(tier="Free"))
        r=relatorio_historicos_api_football(agora=NOW,sessao=self.sess)
        self.assertIn("plano Free",r)
        self.assertIn("/api_football_ontem",r)
        self.assertEqual(self.sess.get.call_count,1)
        self.assertNotIn("never-show-this-cc33",r)

    def test_quota_insuficiente_sem_historicos(self):
        self.sess.get.return_value=res(plan(used=97))
        r=relatorio_historicos_api_football(agora=NOW,sessao=self.sess)
        self.assertIn("Quota insuficiente",r)
        self.assertEqual(self.sess.get.call_count,1)

    def test_falha_ou_plano_inativo_sem_historicos(self):
        self.sess.get.return_value=res(plan(active=False))
        r=relatorio_historicos_api_football(agora=NOW,sessao=self.sess)
        self.assertIn("Conta inativa",r)
        self.assertEqual(self.sess.get.call_count,1)
        self.sess.get.reset_mock()
        self.sess.get.return_value=res({},403)
        r=relatorio_historicos_api_football(agora=NOW,sessao=self.sess)
        self.assertIn("/status indisponível: HTTP 403",r)
        self.assertNotIn("never-show-this-cc33",r)

    def test_missing_key_no_http(self):
        os.environ.pop("API_FOOTBALL_KEY")
        r=relatorio_historicos_api_football(agora=NOW,sessao=self.sess)
        self.assertIn("Chave indisponível",r)
        self.sess.get.assert_not_called()

    def test_api_plan_error_no_fabricated_coverage(self):
        self.sess.get.side_effect=[res(plan())]+[
            res({"errors":{"plan":"season restricted"},"response":[]})
            for _ in LIGAS_AMOSTRA]
        r=relatorio_historicos_api_football(agora=NOW,sessao=self.sess)
        self.assertEqual(self.sess.get.call_count,6)
        self.assertEqual(r.count("cobertura não demonstrada"),5)
        self.assertNotIn("FT com placar 90'",r)

    def test_non_owner_command_does_not_spend_quota(self):
        bot=BotPremiumDiarioCompeticoes.__new__(BotPremiumDiarioCompeticoes)
        bot.username=None
        bot.enviar_mensagem=Mock()
        bot._e_owner_admin=Mock(side_effect=lambda cid,uid: cid==55 and uid==55)
        self.sess.get.return_value=res(plan(used=98))
        with patch("api_football_historicos_shadow.requests.Session",return_value=self.sess):
            bot.processar_comando(54,"/api_football_historicos",user_id=54)
            bot.processar_comando(55,"/api_football_historicos",user_id=54)
            bot.enviar_mensagem.assert_not_called()
            self.sess.get.assert_not_called()
            bot.processar_comando(55,"/api_football_historicos",user_id=55)
            bot.enviar_mensagem.assert_called_once()
            self.assertIn("Quota insuficiente",bot.enviar_mensagem.call_args.args[1])
            self.assertEqual(self.sess.get.call_count,1)

if __name__=="__main__":
    unittest.main()
