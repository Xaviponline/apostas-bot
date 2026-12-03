"""API-Football multi-date coverage probe is owner-only, read-only, quota bounded."""
import os
import unittest
from datetime import datetime
from unittest.mock import Mock, patch
from zoneinfo import ZoneInfo

from api_football_cobertura_shadow import _dia_aceite, relatorio_api_football_cobertura
from main_competicoes import BotPremiumDiarioCompeticoes

AGORA=datetime(2026,12,3,14,0,tzinfo=ZoneInfo("Europe/Lisbon"))

def res(payload, code=200):
    r=Mock(status_code=code)
    r.json.return_value=payload
    return r

def plan(used=3,limit_day=100,active=True):
    return {"errors":[],"response":{
        "subscription":{"active":active,"plan":"Free"},
        "requests":{"current":used,"limit_day":limit_day},
    }}

def jogo(jogo_id=1,casa=100,fora=101,liga=39,data="2026-12-01",estado="FT",season=2026):
    return {
        "fixture":{"id":jogo_id,"date":data+"T19:00:00+00:00","status":{"short":estado}},
        "league":{"id":liga,"season":season},
        "teams":{"home":{"id":casa,"name":"Home"},"away":{"id":fora,"name":"Away"}},
        "score":{"fulltime":{"home":2,"away":0}},
    }

class ApiFootballCoberturaTests(unittest.TestCase):
    def setUp(self):
        env=patch.dict(os.environ,{"API_FOOTBALL_KEY":"never-expose-secret"})
        env.start()
        self.addCleanup(env.stop)
        self.sess=Mock()

    def test_strict_ft_date_and_league_accepted(self):
        g=jogo()
        self.assertEqual(_dia_aceite(g,"2026-12-01",AGORA),(39,2026,1,100,101))
        self.assertIsNone(_dia_aceite(g,"2026-12-02",AGORA))
        self.assertIsNone(_dia_aceite(jogo(estado="AET"),"2026-12-01",AGORA))
        self.assertIsNone(_dia_aceite(jogo(estado="PEN"),"2026-12-01",AGORA))
        self.assertIsNone(_dia_aceite(jogo(estado="NS"),"2026-12-01",AGORA))

    def test_seven_days_exactly_seven_calls_with_dedup_and_local_samples(self):
        responses=[res(plan())]
        # Dec 2-Nov 26 (newest first), one valid match + duplicate per day.
        import datetime as dt
        base=AGORA.date()
        games=[]
        for i in range(1,8):
            d=(base-dt.timedelta(days=i)).isoformat()
            games.append(jogo(100+i,100,101,39,d))
            responses.append(res({"errors":[],"response":[games[-1],games[-1]]}))
        self.sess.get.side_effect=responses
        s=relatorio_api_football_cobertura(dias=7,agora=AGORA,sessao=self.sess)
        self.assertEqual(self.sess.get.call_count,8)
        self.assertIn("Dias consultados: 7/7",s)
        self.assertIn("Jogos recebidos: 14",s)
        self.assertIn("FT completos e únicos: 7",s)
        self.assertIn("duplicados 7",s)
        self.assertIn("casa 4+/3+: 1 | fora 4+/3+: 1",s)
        self.assertNotIn("never-expose-secret",s)
        for i,call in enumerate(self.sess.get.call_args_list[1:],start=1):
            args,kw=call
            self.assertTrue(args[0].endswith("/fixtures"))
            self.assertEqual(kw["params"],{"date":games[i-1]["fixture"]["date"][:10]})

    def test_block_if_quota_reserve_not_met(self):
        self.sess.get.return_value=res(plan(used=80))
        s=relatorio_api_football_cobertura(dias=7,agora=AGORA,sessao=self.sess)
        self.assertIn("Reserva de quota",s)
        self.assertEqual(self.sess.get.call_count,1)
        self.sess.get.reset_mock()
        self.sess.get.return_value=res(plan(used=54))
        s=relatorio_api_football_cobertura(dias=30,agora=AGORA,sessao=self.sess)
        self.assertNotIn("Reserva de quota",s) # 46 left, 30+15.
        self.assertEqual(self.sess.get.call_count,2) # first calendar request after status

    def test_no_http_when_period_invalid_or_missing_key(self):
        for d in (0,-1,1,31,100,7.0,"7",None):
            s=relatorio_api_football_cobertura(dias=d,agora=AGORA,sessao=self.sess)
            self.assertIn("Período inválido",s)
        self.sess.get.assert_not_called()
        os.environ.pop("API_FOOTBALL_KEY")
        s=relatorio_api_football_cobertura(7,AGORA,self.sess)
        self.assertIn("Chave indisponível",s)
        self.sess.get.assert_not_called()

    def test_stop_after_first_api_error_preserve_partial_and_no_secrets(self):
        self.sess.get.side_effect=[
            res(plan()),
            res({"errors":[],"response":[jogo(3,liga=39,data="2026-12-02")]}),
            res({"errors":{"plan":"not allowed never-expose-secret"},"response":[]}),
        ]
        s=relatorio_api_football_cobertura(dias=7,agora=AGORA,sessao=self.sess)
        self.assertEqual(self.sess.get.call_count,3)
        self.assertIn("Dias consultados: 1/7",s)
        self.assertIn("Leitura interrompida:",s)
        self.assertIn("Amostra incompleta",s)
        self.assertIn("Datas efetivamente lidas: 2026-12-02 a 2026-12-02",s)
        self.assertIn("Leitura interrompida: 2026-12-01",s)
        self.assertNotIn("never-expose-secret",s)

    def test_no_unsafe_data_from_other_seasons_or_dates(self):
        import datetime as dt
        self.sess.get.side_effect=[res(plan())]+[
            res({"errors":[],"response":[
                jogo(i+1,liga=39,data=(AGORA.date()-dt.timedelta(days=i)).isoformat(),season=2024),
                jogo(i+100,liga=39,data=(AGORA.date()-dt.timedelta(days=i)).isoformat(),season=2026,estado="PEN"),
            ]}) for i in range(1,8)]
        s=relatorio_api_football_cobertura(dias=7,agora=AGORA,sessao=self.sess)
        self.assertIn("FT completos e únicos: 7",s)
        self.assertIn("FT válidos nas 5 ligas prioritárias/época 2026: 0",s)

    def test_unauthorized_cannot_trigger_requests(self):
        bot=BotPremiumDiarioCompeticoes.__new__(BotPremiumDiarioCompeticoes)
        bot.username=None
        bot.enviar_mensagem=Mock()
        bot._e_owner_admin=Mock(side_effect=lambda cid,uid: cid==44 and uid==44)
        self.sess.get.return_value=res(plan(used=100))
        with patch("api_football_cobertura_shadow.requests.Session",return_value=self.sess):
            bot.processar_comando(45,"/api_football_cobertura 7",user_id=45)
            bot.processar_comando(44,"/api_football_cobertura 30",user_id=45)
            bot.enviar_mensagem.assert_not_called()
            self.sess.get.assert_not_called()
            bot.processar_comando(44,"/api_football_cobertura 7",user_id=44)
            bot.enviar_mensagem.assert_called_once()
            self.assertIn("Reserva de quota",bot.enviar_mensagem.call_args.args[1])
            self.assertEqual(self.sess.get.call_count,1)

if __name__=="__main__":
    unittest.main()
