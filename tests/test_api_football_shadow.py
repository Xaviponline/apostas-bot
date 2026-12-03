"""API-Football voluntary connectivity probe: no secret leak or model writes."""
import os
import unittest
from datetime import datetime
from unittest.mock import Mock, patch
from zoneinfo import ZoneInfo
from fonte_api_football_shadow import relatorio_api_football, BASE
from main_competicoes import BotPremiumDiarioCompeticoes


def _response(payload, status=200):
    r=Mock(status_code=status)
    r.json.return_value=payload
    return r


def _status(current=3,limit=100,active=True):
    return {"errors":[],"results":1,"response":{
        "subscription":{"plan":"Free","active":active},
        "requests":{"current":current,"limit_day":limit},
    }}


def _fixtures():
    return {"errors":[],"results":2,"response":[
        {
            "fixture":{"id":1001,"date":"2026-12-03T19:00:00+00:00"},
            "league":{"id":39,"name":"Premier League","country":"England"},
            "teams":{"home":{"id":21,"name":"Home Club"},
                     "away":{"id":22,"name":"Away Club"}},
        },
        {
            "fixture":{"id":1002,"date":"2026-12-03T20:00:00+00:00"},
            "league":{"id":40,"name":"Championship","country":"England"},
            "teams":{"home":{"id":31,"name":"Other Club"},
                     "away":{"id":32,"name":"Visitor Club"}},
        },
    ]}


class APIFootballProbeTests(unittest.TestCase):
    def setUp(self):
        self.env=patch.dict(os.environ,{"API_FOOTBALL_KEY":"this-is-private-abc"})
        self.env.start()
        self.addCleanup(self.env.stop)
        self.sess=Mock()

    def test_status_uses_zero_fixture_calls_and_hides_api_key(self):
        self.sess.get.return_value=_response(_status())
        result=relatorio_api_football(sessao=self.sess)
        self.assertIn("conta ativa: sim",result)
        self.assertIn("Pedidos hoje: 3 / 100",result)
        self.assertNotIn("this-is-private-abc",result)
        self.assertEqual(self.sess.get.call_count,1)
        args,kw=self.sess.get.call_args
        self.assertEqual(args[0],BASE+"/status")
        self.assertEqual(kw["headers"],{"x-apisports-key":"this-is-private-abc"})
        self.assertIsNone(kw["params"])

    def test_probe_calls_one_fixture_request_after_status(self):
        self.sess.get.side_effect=[_response(_status()),_response(_fixtures())]
        result=relatorio_api_football(
            teste=True,agora=datetime(2026,12,3,15,tzinfo=ZoneInfo("Europe/Lisbon")),
            sessao=self.sess)
        self.assertEqual(self.sess.get.call_count,2)
        args,kw=self.sess.get.call_args
        self.assertEqual(args[0],BASE+"/fixtures")
        self.assertEqual(kw["params"],{"date":"2026-12-03"})
        self.assertIn("Fixtures recebidos: 2",result)
        self.assertIn("Jogos com IDs de ambas as equipas: 2/2",result)
        self.assertIn("IDs API-Football ≠ IDs ESPN",result)
        self.assertNotIn("this-is-private-abc",result)

    def test_missing_key_makes_no_http(self):
        os.environ.pop("API_FOOTBALL_KEY",None)
        r=relatorio_api_football(teste=True,sessao=self.sess)
        self.assertIn("não disponível",r)
        self.sess.get.assert_not_called()

    def test_block_inactive_subscription(self):
        self.sess.get.return_value=_response(_status(active=False))
        r=relatorio_api_football(teste=True,sessao=self.sess)
        self.assertIn("Conta inativa",r)
        self.assertEqual(self.sess.get.call_count,1)

    def test_block_exhausted_and_unknown_quota(self):
        for response in (_status(100,100),{"errors":[],"response":{
            "subscription":{"plan":"Free","active":True},
            "requests":{"current":None,"limit_day":100}}}):
            self.sess.get.reset_mock()
            self.sess.get.return_value=_response(response)
            r=relatorio_api_football(teste=True,sessao=self.sess)
            self.assertIn("Quota desconhecida ou esgotada",r)
            self.assertEqual(self.sess.get.call_count,1)

    def test_invalid_key_or_http_denied_fails_closed(self):
        self.sess.get.return_value=_response({},403)
        r=relatorio_api_football(teste=True,sessao=self.sess)
        self.assertIn("HTTP 403",r)
        self.assertNotIn("this-is-private-abc",r)
        self.assertEqual(self.sess.get.call_count,1)

    def test_fixture_plan_error_shows_no_fake_games(self):
        self.sess.get.side_effect=[
            _response(_status()),
            _response({"errors":{"plan":"Not available"},"response":[]}),
        ]
        r=relatorio_api_football(teste=True,sessao=self.sess)
        self.assertIn("/fixtures indisponível",r)
        self.assertNotIn("Fixtures recebidos",r)

    def test_empty_fixtures_not_treated_as_guarantee_no_real_matches(self):
        self.sess.get.side_effect=[
            _response(_status()),
            _response({"errors":[],"results":0,"response":[]}),
        ]
        r=relatorio_api_football(teste=True,sessao=self.sess)
        self.assertIn("Fixtures recebidos: 0",r)
        self.assertIn("não significa que não existam jogos reais",r)

    def test_owner_only_no_api_access_from_other_chat(self):
        bot=BotPremiumDiarioCompeticoes.__new__(BotPremiumDiarioCompeticoes)
        bot.username=None
        bot.enviar_mensagem=Mock()
        bot._e_owner_admin=Mock(side_effect=lambda chat_id,user_id:
                                chat_id==55 and user_id==55)
        self.sess.get.return_value=_response(_status())
        with patch("fonte_api_football_shadow.requests.Session",return_value=self.sess):
            bot.processar_comando(54,"/api_football_status",user_id=54)
            bot.processar_comando(55,"/api_football_teste",user_id=54)
            bot.enviar_mensagem.assert_not_called()
            self.sess.get.assert_not_called()
            bot.processar_comando(55,"/api_football_status",user_id=55)
            bot.enviar_mensagem.assert_called_once()
            self.assertIn("API-FOOTBALL",bot.enviar_mensagem.call_args.args[1])
            self.assertEqual(self.sess.get.call_count,1)

if __name__=="__main__":
    unittest.main()
