import unittest
from datetime import datetime,timedelta,timezone
from unittest.mock import Mock,patch

from api_football_forca_shadow import _fit_forca,_lambdas,_score_probs,_avaliar,UNIVERSO,EXTRA
from api_football_cobertura_contextual_shadow import _ancoras,_estado_book,auditar_betano
from api_football_backtest_shadow import MERCADOS
from main_competicoes import BotPremiumDiarioCompeticoes

NOW=datetime(2026,12,4,10,tzinfo=timezone.utc)
DAY=(NOW+timedelta(days=1)).date()
KO=NOW+timedelta(days=1,hours=5)

def jogo(i,d):
    return {"event_ref":f"af:v3:fixture:{i}","timestamp":d.timestamp(),
            "casa_id":1 if i%2 else 2,"fora_id":2 if i%2 else 1,
            "golos_casa":i%3,"golos_fora":1}

def af(i=1,casa="Home United",fora="Away City"):
    return {"event_ref":f"af:v3:fixture:{i}","liga_codigo":39,"liga":"Premier League",
            "pais":"England","casa":casa,"fora":fora,"timestamp":KO.timestamp()}

def op(i="x",casa="Home United",fora="Away City",tid=1):
    return {"fixtureId":i,"participant1Name":casa,"participant2Name":fora,
            "startTime":KO.isoformat(),"tournamentName":"Premier League","tournamentId":tid}

class ForceTests(unittest.TestCase):
    def test_distribution_and_universe(self):
        self.assertEqual(len(set(UNIVERSO)),30)
        self.assertEqual(len(EXTRA),18)
        for h,a in ((.2,.2),(3.8,3.8),(1.2,1.8)):
            f=_score_probs(h,a)
            g=_score_probs(h,a,-.08)
            for probs in (f,g):
                self.assertTrue(all(0<=x<=1 for x in probs))
                self.assertAlmostEqual(sum(probs[4:]),1)
                self.assertLessEqual(probs[0],probs[1])
            self.assertGreater(g[5],f[5])

    def test_fit_and_strict_temporal_separation(self):
        start=datetime(2026,8,1,12,tzinfo=timezone.utc)
        hist=[jogo(i*3+k,start+timedelta(days=i,hours=k)) for i in range(40) for k in range(3)]
        fit=_fit_forca(hist)
        self.assertIsNotNone(fit)
        self.assertTrue(all(.2<=x<=3.8 for x in _lambdas(hist[0],fit)))
        def model(j,prior):
            self.assertTrue(all(datetime.fromtimestamp(p["timestamp"],timezone.utc).date()<
                                datetime.fromtimestamp(j["timestamp"],timezone.utc).date() for p in prior))
            return {"probabilidades":dict(zip(MERCADOS,(.4,.7,.5,.8,.5,.2,.3)))}
        with patch("api_football_forca_shadow._analise",side_effect=model):
            rows,n,c=_avaliar(hist)
        self.assertEqual((len(rows),n,c),(36,36,36))
        self.assertEqual(rows[0][4][4:],rows[0][0][4:])

class CoverageTests(unittest.TestCase):
    def test_anchors_exclusive_and_minimum_support(self):
        pairs=[(af(i),op(str(i))) for i in range(3)]
        self.assertEqual(_ancoras(pairs),{(39,"1"):3})
        self.assertEqual(_ancoras(pairs[:2]),{})
        self.assertEqual(_ancoras(pairs+[(af(9),op("9",tid=2))]),{})

    def test_bookmaker_state_and_payload_validation(self):
        j,i=af(),op()
        raw=dict(i,bookmakerOdds={"betano.pt":{"bookmakerIsActive":True,"markets":{
            "1":{"marketActive":True,"outcomes":{"1":{"players":{"1":{"active":True,"price":1.5,
                "changedAt":NOW.isoformat()}}}}}}}})
        self.assertEqual(_estado_book(raw,j,i,NOW),"preço ativo e recente")
        self.assertEqual(_estado_book(dict(raw,fixtureId="wrong"),j,i,NOW),"payload/ID não comprovado")
        self.assertEqual(_estado_book(dict(raw,bookmakerOdds={}),j,i,NOW),"Betano ausente")
        player=raw["bookmakerOdds"]["betano.pt"]["markets"]["1"]["outcomes"]["1"]["players"]["1"]
        for ts in ("",(NOW-timedelta(hours=8)).isoformat(),(NOW+timedelta(hours=1)).isoformat()):
            player["changedAt"]=ts
            self.assertEqual(_estado_book(raw,j,i,NOW),"preço ativo; frescura não comprovada")
        raw["bookmakerOdds"]["betano.pt"]["suspended"]=True
        self.assertEqual(_estado_book(raw,j,i,NOW),"Betano suspensa")

    def test_quota_and_sample_cap(self):
        odds=Mock(papi_bookmaker="betano.pt",contexto_operacao=None)
        out="\n".join(auditar_betano([af()],[op()],NOW,DAY,odds,lambda *a:False))
        self.assertIn("Reserva reforçada",out)
        odds._get_papi.assert_not_called()
        odds._get_papi.return_value=dict(op(),bookmakerOdds={})
        out="\n".join(auditar_betano([af()],[op()],NOW,DAY,odds,lambda *a:True))
        self.assertIn("Betano ausente",out)
        odds._get_papi.assert_called_once()
        self.assertEqual(odds._get_papi.call_args.args[0],"/odds")

    def test_owner_only(self):
        bot=BotPremiumDiarioCompeticoes.__new__(BotPremiumDiarioCompeticoes)
        bot.username=None
        bot.enviar_mensagem=Mock()
        bot.odds=Mock()
        bot._quota_permite_captura=Mock()
        bot._e_owner_admin=Mock(side_effect=lambda cid,uid: cid==45 and uid==45)
        bot._iniciar_af_shadow=Mock()
        bot.processar_comando(45,"/api_football_forca_shadow",user_id=44)
        bot._iniciar_af_shadow.assert_not_called()
        bot.processar_comando(45,"/api_football_forca_shadow",user_id=45)
        bot._iniciar_af_shadow.assert_called_once()
        with patch("api_football_identidade_shadow.relatorio_identidade_shadow",return_value="audit") as audit:
            for cmd in ("escala","betano"):
                bot.processar_comando(45,f"/api_football_{cmd}_shadow",user_id=44)
            audit.assert_not_called()
            for cmd in ("escala","betano"):
                bot.processar_comando(45,f"/api_football_{cmd}_shadow",user_id=45)
                self.assertTrue(audit.call_args.kwargs[cmd])
