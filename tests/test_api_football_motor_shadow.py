"""No odds, no writes, quota-bounded multi-league API-Football SHADOW."""
import os
import unittest
from datetime import datetime, timedelta, timezone
from unittest.mock import Mock,patch
from zoneinfo import ZoneInfo
from api_football_motor_shadow import (
    _fixture,_fulltime,_historico,_analise,relatorio_motor_shadow
)
from main_competicoes import BotPremiumDiarioCompeticoes

NOW=datetime(2026,12,3,14,0,tzinfo=ZoneInfo("Europe/Lisbon"))

def res(payload,status=200):
    m=Mock(status_code=status)
    m.json.return_value=payload
    return m

def plan(tier="Pro",used=1,limit=7500,active=True):
    return {"errors":[],"response":{
        "subscription":{"active":active,"plan":tier},
        "requests":{"current":used,"limit_day":limit},
    }}

def f(k=1,lid=39,season=2026,hid=1,aid=2,status="FT",date="2026-11-28T15:00:00+00:00",gh=2,ga=1):
    return {
        "fixture":{"id":k,"date":date,"status":{"short":status}},
        "league":{"id":lid,"season":season,"name":"Premier League"},
        "teams":{"home":{"id":hid,"name":"Home United"},"away":{"id":aid,"name":"Away FC"}},
        "score":{"fulltime":{"home":gh,"away":ga}},
    }

def histories(lid=39):
    out=[]
    for i in range(12):
        # 12 older results: real timestamps in previous weeks
        d=(NOW-timedelta(days=12+i)).isoformat()
        out.append(f(k=100+i,lid=lid,hid=1 if i%2 else 2,
                     aid=2 if i%2 else 1,date=d,
                     gh=i%3,ga=(i+1)%3))
    return out

class ApiFootballMotorShadowTests(unittest.TestCase):
    def setUp(self):
        env=patch.dict(os.environ,{"API_FOOTBALL_KEY":"never-echo-key-af"})
        env.start()
        self.addCleanup(env.stop)
        self.sess=Mock()

    def test_strict_ft_90_minutes_and_independent_provider_ids(self):
        base=_fixture(f(k=7))
        self.assertEqual(base["event_ref"],"af:v3:fixture:7")
        self.assertEqual(base["liga_codigo"],39)
        self.assertEqual(base["provider"],"API-FOOTBALL-V3")
        p=_fulltime(base,NOW)
        self.assertEqual((p["golos_casa"],p["golos_fora"]),(2,1))
        self.assertNotIn("raw",p)
        self.assertIsNone(_fulltime(_fixture(f(status="AET")),NOW))
        self.assertIsNone(_fulltime(_fixture(f(status="PEN")),NOW))
        self.assertIsNone(_fulltime(_fixture(f(date="2026-12-05T15:00:00+00:00")),NOW))
        self.assertIsNone(_fixture(f(hid=2,aid=2)))
        self.assertIsNone(_fixture(f(k=0)))

    def test_no_mixing_league_season_and_dedup(self):
        vals=histories()
        src=vals+[vals[0],f(k=200,lid=40),f(k=201,season=2025),f(k=202,status="PEN")]
        hist=_historico(src,39,2026,NOW)
        self.assertEqual(len(hist),12)
        self.assertEqual(hist[0]["provider"],"API-FOOTBALL-V3")
        self.assertEqual(hist[0]["season"],2026)
        self.assertTrue(all(x["liga_codigo"]==39 for x in hist))

    def test_pure_original_poisson_without_especific_espn_audit(self):
        hist=_historico(histories(),39,2026,NOW)
        jogo=_fixture(f(k=999,status="NS",date="2026-12-04T20:00:00+00:00"))
        with patch("lambda_espn_eventos_shadow.auditar_eventos",side_effect=AssertionError("cannot call ESPN")):
            out=_analise(jogo,hist)
        self.assertEqual(out["provider"],"API-FOOTBALL-V3")
        self.assertEqual(out["event_ref"],"af:v3:fixture:999")
        self.assertGreaterEqual(out["qualidade"],0)
        self.assertLessEqual(out["qualidade"],100)
        self.assertGreater(out["probabilidades"]["Under 3.5 Golos"],0.0)
        self.assertLess(out["probabilidades"]["Under 3.5 Golos"],1.0)
        self.assertEqual(out["amostra_casa"],8)
        self.assertEqual(out["amostra_fora"],8)
        self.assertEqual(out["historicos"],12)

    def test_no_predictions_when_only_three_historical_games(self):
        short=_historico(histories()[:3],39,2026,NOW)
        jogo=_fixture(f(k=999,status="NS",date="2026-12-04T20:00:00+00:00"))
        self.assertIsNone(_analise(jogo,short))

    def test_free_plan_does_not_consume_history_quota(self):
        self.sess.get.return_value=res(plan(tier="Free",used=2,limit=100))
        output=relatorio_motor_shadow(max_ligas=60,agora=NOW,sessao=self.sess)
        self.assertIn("Free não permite históricos",output)
        self.assertIn("Zero pedidos a /fixtures",output)
        self.assertEqual(self.sess.get.call_count,1)
        self.assertNotIn("never-echo-key-af",output)

    def test_paid_30_league_default_one_date_one_history_and_model(self):
        # 1 future league, only one league-history request is ever issued.
        tomorrow=f(k=999,status="NS",date="2026-12-04T20:00:00+00:00")
        self.sess.get.side_effect=[
            res(plan()),
            res({"errors":[],"response":[tomorrow]}),
            res({"errors":[],"response":histories()}),
        ]
        out=relatorio_motor_shadow(max_ligas=30,agora=NOW,sessao=self.sess)
        self.assertIn("Competições no calendário: 1",out)
        self.assertIn("Históricos solicitados: até 1 ligas",out)
        self.assertIn("Partidas FT válidas nas ligas consultadas: 12",out)
        self.assertIn("Jogos com amostras aptas para o cálculo: 1",out)
        self.assertIn("Under 3.5",out)
        self.assertIn("SEM odds/apostas",out)
        self.assertNotIn("never-echo-key-af",out)
        self.assertEqual(self.sess.get.call_count,3)
        calendar=self.sess.get.call_args_list[1]
        history=self.sess.get.call_args_list[2]
        self.assertEqual(calendar.kwargs["params"],{"date":"2026-12-04"})
        self.assertEqual(history.kwargs["params"],{"league":39,"season":2026})
        self.assertTrue(history.args[0].endswith("/fixtures"))

    def test_paid_quota_guard_rejects_without_fixture_requests(self):
        self.sess.get.return_value=res(plan(used=7490,limit=7500))
        out=relatorio_motor_shadow(30,agora=NOW,sessao=self.sess)
        self.assertIn("Quota insuficiente",out)
        self.assertEqual(self.sess.get.call_count,1)

    def test_unknown_plan_and_bad_limit_fail_closed(self):
        self.sess.get.return_value=res(plan(tier="mystery"))
        output=relatorio_motor_shadow(10,agora=NOW,sessao=self.sess)
        self.assertIn("Plano não reconhecido",output)
        self.assertEqual(self.sess.get.call_count,1)
        self.sess.get.reset_mock()
        out=relatorio_motor_shadow(201,agora=NOW,sessao=self.sess)
        self.assertIn("Escolhe 10, 30, 60, 100, 150 ou 200",out)
        self.sess.get.assert_not_called()

    def test_expanded_cap_and_coverage_reasons(self):
        day="2026-12-04T20:00:00+00:00"
        valid=f(k=999,status="NS",date=day)
        valid["league"]["country"]="England"
        self.sess.get.side_effect=[
            res(plan()),
            res({"response":[valid,valid,f(k=998,status="TBD",date=day),
                f(k=997,status="NS",date="2026-12-05T20:00:00+00:00"),
                f(k=996,lid=40,status="NS",date=day)]}),
            res({"response":histories()}),
            res({"response":[]}),
        ]
        out=relatorio_motor_shadow(200,agora=NOW,sessao=self.sess)
        self.assertIn("máximo 200",out)
        self.assertIn("2 jogos futuros com IDs",out)
        self.assertIn("Consultas tentadas: 2",out)
        self.assertIn("Jogos com amostras aptas para o cálculo: 1",out)
        self.assertIn("England 1",out)
        self.assertIn("base FT inferior a 10 1",out)
        self.assertIn("duplicado 1",out)
        self.assertIn("fora da data local 1",out)
        self.assertIn("estado/horário não elegível 1",out)
        self.assertEqual(self.sess.get.call_count,4)

    def test_expanded_cap_respects_quota(self):
        self.sess.get.return_value=res(plan(used=7280))
        out=relatorio_motor_shadow(200,agora=NOW,sessao=self.sess)
        self.assertIn("Quota insuficiente",out)
        self.assertEqual(self.sess.get.call_count,1)

    def test_deadline_reports_unconsulted_games(self):
        self.sess.get.side_effect=[
            res(plan()),
            res({"response":[f(k=999,status="NS",date="2026-12-04T20:00:00+00:00")]}),
        ]
        with patch("api_football_motor_shadow.monotonic",side_effect=[0,91]):
            out=relatorio_motor_shadow(200,agora=NOW,sessao=self.sess)
        self.assertIn("não consultados (interrupção): 1",out)
        self.assertIn("tempo máximo de execução",out)
        self.assertEqual(self.sess.get.call_count,2)

    def test_non_owner_gets_no_api_calls(self):
        bot=BotPremiumDiarioCompeticoes.__new__(BotPremiumDiarioCompeticoes)
        bot.username=None
        bot.enviar_mensagem=Mock()
        bot._iniciar_af_shadow=lambda chat,nome,funcao:bot.enviar_mensagem(chat,funcao())
        bot._e_owner_admin=Mock(side_effect=lambda cid,uid: cid==45 and uid==45)
        self.sess.get.return_value=res(plan(tier="Free",used=2,limit=100))
        with patch("api_football_motor_shadow.requests.Session",return_value=self.sess):
            bot.processar_comando(45,"/api_football_motor_shadow 60",user_id=44)
            bot.processar_comando(44,"/api_football_motor_shadow 60",user_id=45)
            self.sess.get.assert_not_called()
            bot.enviar_mensagem.assert_not_called()
            bot.processar_comando(45,"/api_football_motor_shadow 60",user_id=45)
            self.assertEqual(self.sess.get.call_count,1)
            bot.enviar_mensagem.assert_called_once()

if __name__=="__main__":
    unittest.main()
