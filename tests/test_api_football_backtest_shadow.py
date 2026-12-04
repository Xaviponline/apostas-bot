import unittest
from datetime import datetime,timedelta,timezone
from unittest.mock import patch,Mock
from collections import Counter

from api_football_backtest_shadow import _avaliar_liga,_metricas,_observados,_baseline,MERCADOS,relatorio_backtest_af
from api_football_identidade_shadow import _relatorio_lacunas
from main_competicoes import BotPremiumDiarioCompeticoes

NOW=datetime(2026,12,4,10,tzinfo=timezone.utc)
DAY=(NOW+timedelta(days=1)).date()
KO=NOW+timedelta(days=1,hours=5)

def jogo(i,d):
    return {"event_ref":f"af:v3:fixture:{i}","timestamp":d.timestamp(),
            "golos_casa":i%3,"golos_fora":1}

def af(i=1,casa="Home United",fora="Away City"):
    return {"event_ref":f"af:v3:fixture:{i}","liga_codigo":39,"liga":"Premier League",
            "casa":casa,"fora":fora,"timestamp":KO.timestamp()}

def op(i="x",casa="Home United FC",fora="Different City",ts=KO):
    return {"fixtureId":i,"participant1Name":casa,"participant2Name":fora,
            "startTime":ts.isoformat(),"tournamentName":"Premier League"}

class BacktestTests(unittest.TestCase):
    def test_strict_temporal_separation_and_same_day_exclusion(self):
        start=datetime(2025,8,1,12,tzinfo=timezone.utc)
        hist=[jogo(i*2+k,start+timedelta(days=i,hours=k)) for i in range(30) for k in range(2)]
        hist.sort(key=lambda p:p["timestamp"],reverse=True)
        def model(j,prior):
            self.assertTrue(prior)
            self.assertTrue(all(datetime.fromtimestamp(p["timestamp"],timezone.utc).date()<
                                datetime.fromtimestamp(j["timestamp"],timezone.utc).date() for p in prior))
            self.assertEqual(prior,sorted(prior,key=lambda p:p["timestamp"],reverse=True))
            return {"probabilidades":dict.fromkeys(MERCADOS,.5)}
        with patch("api_football_backtest_shadow._analise",side_effect=model):
            rows,n,corte=_avaliar_liga(hist)
        self.assertEqual(n,18)
        self.assertEqual(len(rows),18)
        self.assertEqual(corte,(start+timedelta(days=21)).date())
        self.assertAlmostEqual(sum(rows[0][1][4:]),1)

    def test_scores_and_short_history(self):
        rows=[((.8,)*7,(.5,)*7,(1,)*7),((.2,)*7,(.5,)*7,(0,)*7)]
        bs,ref,ll,lr,p,y=_metricas(rows,0)
        self.assertAlmostEqual(bs,.04)
        self.assertAlmostEqual(ref,.25)
        self.assertLess(ll,lr)
        self.assertEqual(_avaliar_liga([jogo(1,NOW)]),([],0,None))
        self.assertAlmostEqual(sum(_baseline([])[4:]),1)

    def test_invalid_key_no_network(self):
        s=Mock()
        with patch.dict("os.environ",{"API_FOOTBALL_KEY":""}):
            out=relatorio_backtest_af(NOW,s)
        self.assertIn("Chave indisponível",out)
        s.get.assert_not_called()

    def test_quota_guard(self):
        s=Mock()
        with patch.dict("os.environ",{"API_FOOTBALL_KEY":"never_echo"}),patch(
            "api_football_backtest_shadow._pedir",return_value=(
                {"response":{"subscription":{"active":True,"plan":"pro"},
                             "requests":{"current":7470,"limit_day":7500}}},None)) as call:
            out=relatorio_backtest_af(NOW,s)
        self.assertIn("Quota insuficiente",out)
        self.assertNotIn("never_echo",out)
        self.assertEqual(call.call_count,1)

class GapTests(unittest.TestCase):
    def test_unique_hint_is_not_a_match(self):
        out="\n".join(_relatorio_lacunas([af()],[op()],NOW,DAY))
        self.assertIn("Candidatos controlados: 0",out)
        self.assertIn("Pistas únicas (apenas uma equipa + hora): 1",out)
        self.assertIn("NÃO correspondências",out)

    def test_ambiguity_and_time(self):
        out="\n".join(_relatorio_lacunas([af()],[op(),op("y",fora="Other")],NOW,DAY))
        self.assertIn("múltiplas pistas: 1",out)
        out="\n".join(_relatorio_lacunas([af()],[op(ts=KO+timedelta(minutes=31))],NOW,DAY))
        self.assertIn("Pistas únicas (apenas uma equipa + hora): 0",out)

    def test_reused_id_rejected(self):
        out="\n".join(_relatorio_lacunas([af(),af(2,fora="Different City")],[op()],NOW,DAY))
        self.assertIn("ID duplicado/já usado: 1",out)
        self.assertIn("Pistas únicas (apenas uma equipa + hora): 0",out)

    def test_owner_only(self):
        bot=BotPremiumDiarioCompeticoes.__new__(BotPremiumDiarioCompeticoes)
        bot.username=None
        bot.enviar_mensagem=Mock()
        bot._iniciar_af_shadow=lambda chat,nome,funcao:bot.enviar_mensagem(chat,funcao())
        bot.odds=Mock()
        bot._quota_permite_captura=Mock()
        bot._e_owner_admin=Mock(side_effect=lambda cid,uid: cid==45 and uid==45)
        with patch("api_football_backtest_shadow.relatorio_backtest_af",return_value="audit") as audit:
            bot.processar_comando(45,"/api_football_backtest_shadow",user_id=44)
            audit.assert_not_called()
            bot.processar_comando(45,"/api_football_backtest_shadow",user_id=45)
            audit.assert_called_once()
        with patch("api_football_identidade_shadow.relatorio_identidade_shadow",return_value="audit") as audit:
            bot.processar_comando(45,"/api_football_lacunas_shadow",user_id=44)
            audit.assert_not_called()
            bot.processar_comando(45,"/api_football_lacunas_shadow",user_id=45)
            audit.assert_called_once()
            self.assertTrue(audit.call_args.kwargs["lacunas"])
