import unittest
from datetime import datetime,timedelta,timezone
from unittest.mock import Mock,patch

from api_football_modelos_shadow import _mistura,_ajustar,_comparar_liga,relatorio_modelos_af,MERCADOS
from api_football_contexto_shadow import auditar_contexto,_pares_contexto
from main_competicoes import BotPremiumDiarioCompeticoes

NOW=datetime(2026,12,4,10,tzinfo=timezone.utc)
DAY=(NOW+timedelta(days=1)).date()
KO=NOW+timedelta(days=1,hours=5)

def jogo(i,d):
    return {"event_ref":f"af:v3:fixture:{i}","timestamp":d.timestamp(),
            "golos_casa":i%3,"golos_fora":1}

def af(i=1,lid=40,pais="England",casa="Bristol City",fora="Swansea"):
    return {"event_ref":f"af:v3:fixture:{i}","liga_codigo":lid,"liga":"Championship",
            "pais":pais,"casa":casa,"fora":fora,"timestamp":KO.timestamp()}

def op(i="x",casa="Bristol City",fora="Swansea City",liga="Championship",ts=KO):
    return {"fixtureId":i,"participant1Name":casa,"participant2Name":fora,
            "startTime":ts.isoformat(),"tournamentName":liga}

class ModelTests(unittest.TestCase):
    def test_blend_coherence_and_fallback(self):
        p=(.4,.7,.5,.8,.5,.2,.3)
        b=(.5,.8,.6,.7,.4,.3,.3)
        r=_mistura(p,b,(.25,.75))
        self.assertAlmostEqual(sum(r[4:]),1)
        self.assertLessEqual(r[0],r[1])
        self.assertEqual(_ajustar([]),((.5,.5),False))
        y=(1,1,1,1,1,0,0)
        weights,ok=_ajustar([(p,b,y)]*30)
        self.assertTrue(ok)
        self.assertIn(weights[0],(0,.25,.5,.75,1))
        self.assertEqual(weights[1],1)

    def test_cutoff_and_no_test_labels_in_fit(self):
        start=datetime(2026,8,1,12,tzinfo=timezone.utc)
        hist=[jogo(i*3+k,start+timedelta(days=i,hours=k)) for i in range(40) for k in range(3)]
        def model(j,prior):
            self.assertTrue(all(datetime.fromtimestamp(p["timestamp"],timezone.utc).date()<
                                datetime.fromtimestamp(j["timestamp"],timezone.utc).date() for p in prior))
            return {"probabilidades":dict(zip(MERCADOS,(.4,.7,.5,.8,.5,.2,.3)))}
        with patch("api_football_modelos_shadow._analise",side_effect=model),patch(
            "api_football_modelos_shadow._ajustar",return_value=((.25,.75),True)) as fit:
            rows,n,c,w,ok=_comparar_liga(hist)
        self.assertEqual((len(rows),n,c),(36,36,36))
        fit.assert_called_once()
        self.assertEqual(len(fit.call_args.args[0]),36)
        self.assertTrue(ok)
        self.assertEqual(w,(.25,.75))
        self.assertAlmostEqual(sum(rows[0][3][4:]),1)

    def test_quota_guard(self):
        s=Mock()
        with patch.dict("os.environ",{"API_FOOTBALL_KEY":"never_echo"}),patch(
            "api_football_modelos_shadow._pedir",return_value=(
                {"response":{"subscription":{"active":True,"plan":"pro"},
                             "requests":{"current":7470,"limit_day":7500}}},None)) as call:
            out=relatorio_modelos_af(NOW,s)
        self.assertIn("Quota insuficiente",out)
        self.assertNotIn("never_echo",out)
        self.assertEqual(call.call_count,1)

class ContextTests(unittest.TestCase):
    def test_scoped_pair_and_rejections(self):
        self.assertTrue(_pares_contexto(af(),op()))
        self.assertFalse(_pares_contexto(af(lid=39),op()))
        self.assertFalse(_pares_contexto(af(pais="Wales"),op()))
        self.assertFalse(_pares_contexto(af(),op(liga="Premier League")))
        self.assertFalse(_pares_contexto(af(),op(fora="Swansea City U19")))
        self.assertFalse(_pares_contexto(af(),op(casa="Different City")))

    def test_new_candidate_and_ambiguity(self):
        out="\n".join(auditar_contexto([af()],[op()],NOW,DAY))
        self.assertIn("Base controlada: 0 | novos candidatos contextuais: 1",out)
        out="\n".join(auditar_contexto([af()],[op(),op("y")],NOW,DAY))
        self.assertIn("novos candidatos contextuais: 0",out)
        out="\n".join(auditar_contexto([af(),af(2)],[op()],NOW,DAY))
        self.assertIn("novos candidatos contextuais: 0",out)
        out="\n".join(auditar_contexto([af()],[op(ts=KO+timedelta(minutes=31))],NOW,DAY))
        self.assertIn("novos candidatos contextuais: 0",out)
        out="\n".join(auditar_contexto([af(),af(2,fora="Swansea City")],[op()],NOW,DAY))
        self.assertIn("Base controlada: 1 | novos candidatos contextuais: 0",out)

    def test_owner_only(self):
        bot=BotPremiumDiarioCompeticoes.__new__(BotPremiumDiarioCompeticoes)
        bot.username=None
        bot.enviar_mensagem=Mock()
        bot.odds=Mock()
        bot._quota_permite_captura=Mock()
        bot._e_owner_admin=Mock(side_effect=lambda cid,uid: cid==45 and uid==45)
        bot._iniciar_af_shadow=Mock()
        bot.processar_comando(45,"/api_football_modelos_shadow",user_id=44)
        bot._iniciar_af_shadow.assert_not_called()
        bot.processar_comando(45,"/api_football_modelos_shadow",user_id=45)
        bot._iniciar_af_shadow.assert_called_once()
        with patch("api_football_identidade_shadow.relatorio_identidade_shadow",return_value="audit") as audit:
            bot.processar_comando(45,"/api_football_contexto_shadow",user_id=44)
            audit.assert_not_called()
            bot.processar_comando(45,"/api_football_contexto_shadow",user_id=45)
            audit.assert_called_once()
            self.assertTrue(audit.call_args.kwargs["contexto"])
