"""Test the December 1 prospective 50/50 challenger without contaminating cohorts."""
import json
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import Mock, patch

from estatisticas_espn import EstatisticasESPN
from lambda_prospectivo_shadow import criar_registo
from lambda_regressao_futuro_shadow import (
    INICIO, META_JOGOS, META_DIAS, VERSAO, congelar_regressao,
    _verificar_congelado, _amostra, relatorio_lambda_regressao_futura,
)
from main_competicoes import BotPremiumDiarioCompeticoes


def _exemplo(i=1, kickoff=None, capture=None, gc=2, gf=1,
             lc=1.1, lf=1.9, bc=1.7, bf=1.1, liga="eng.1"):
    kickoff=kickoff or datetime(2026,12,2,18,tzinfo=timezone.utc)
    capture=capture or kickoff-timedelta(hours=5)
    jogo={
        "id":970000+i,"timestamp":kickoff.timestamp(),
        "casa_id":501+i,"fora_id":1001+i,
        "casa":f"Casa{i}","fora":f"Fora{i}","liga_codigo":liga,
    }
    analise={
        "jogo":jogo,"liga_codigo":liga,
        "lambda_casa":lc,"lambda_fora":lf,
        "media_liga_casa":bc,"media_liga_fora":bf,
        "probabilidades":EstatisticasESPN._probabilidades(lc,lf),
    }
    with patch("lambda_prospectivo_shadow.datetime",wraps=datetime) as fake_clock:
        fake_clock.now.return_value=capture
        r=criar_registo(analise)
    final={
        "versao":1, "chave":r["chave"],"jogo":r["jogo"],
        "liga_codigo":liga,"golos_casa":gc,"golos_fora":gf,
        "fonte":"ESPN_STATUS_FINAL",
    }
    return r,final


def _save(path,rows):
    path.write_text(
        "".join(json.dumps(r,ensure_ascii=False)+"\n" for r in rows),
        encoding="utf-8"
    )


class Regressao5050ProspectiveTests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name)
        self.path=self.root/"lambda_prospectivo_shadow.jsonl"
        self.res=self.root/"lambda_prospectivo_resultados.jsonl"

    def test_formula_is_exactly_fifty_fifty_home_away(self):
        a=EstatisticasESPN._probabilidades(1.1,1.9)
        r=congelar_regressao(1.1,1.9,1.7,1.1,a)
        self.assertEqual(r["versao"],VERSAO)
        self.assertEqual(r["peso_original"],.5)
        self.assertAlmostEqual(r["lambdas_5050"]["casa"],1.4)
        self.assertAlmostEqual(r["lambdas_5050"]["fora"],1.5)
        self.assertAlmostEqual(sum(r["original_1x2"].values()),1.)
        self.assertAlmostEqual(sum(r["alternativa_1x2"].values()),1.)
        self.assertAlmostEqual(
            r["poisson_original"]["Under 2.5 Golos"]+
            r["poisson_original"]["Over 2.5 Golos"],1.)
        self.assertAlmostEqual(
            r["poisson_5050"]["Under 2.5 Golos"]+
            r["poisson_5050"]["Over 2.5 Golos"],1.)

    def test_invalid_baselines_or_probabilities_not_frozen(self):
        p=EstatisticasESPN._probabilidades(1.1,1.9)
        for bad in (None, float("nan"), 0, float("inf"), -1, True):
            self.assertIsNone(congelar_regressao(1.1,1.9,bad,1.1,p))
        self.assertIsNone(congelar_regressao(1.1,1.9,1.7,1.1,dict(p,**{
            "Under 3.5 Golos": .99
        })))

    def test_new_snapshots_freeze_and_old_do_not(self):
        a,f=_exemplo()
        self.assertIn("comparador_regressao_golos_v1",a)
        self.assertIn("comparador_golos_v1",a)
        self.assertIsNotNone(_verificar_congelado(a))
        old,_=_exemplo(2,kickoff=datetime(2026,11,30,18,tzinfo=timezone.utc),
                        capture=datetime(2026,11,30,11,tzinfo=timezone.utc))
        self.assertNotIn("comparador_regressao_golos_v1",old)
        self.assertIn("comparador_golos_v1",old)

    def test_before_cut_capture_for_future_kickoff_not_included(self):
        a,f=_exemplo(capture=datetime(2026,11,30,20,tzinfo=timezone.utc))
        self.assertNotIn("comparador_regressao_golos_v1",a)
        _save(self.path,[a]);_save(self.res,[f])
        msg=relatorio_lambda_regressao_futura(self.path)
        self.assertIn("Previsões novas válidas pré-jogo: 0",msg)
        self.assertIn("resultados de jogos",msg)

    def test_kickoff_before_cut_not_eligible_even_if_capture_after(self):
        a,f=_exemplo(kickoff=datetime(2026,11,30,19,tzinfo=timezone.utc),
                      capture=datetime(2026,12,1,1,tzinfo=timezone.utc))
        self.assertNotIn("comparador_regressao_golos_v1",a)
        _save(self.path,[a]);_save(self.res,[f])
        msg=relatorio_lambda_regressao_futura(self.path)
        self.assertIn("Previsões novas válidas pré-jogo: 0",msg)

    def test_pregame_eligible_no_http_or_writes(self):
        a,f=_exemplo()
        _save(self.path,[a]);_save(self.res,[f])
        before=(self.path.read_bytes(),self.res.read_bytes())
        with patch("requests.sessions.Session.get",side_effect=AssertionError("HTTP")):
            msg=relatorio_lambda_regressao_futura(self.path)
        self.assertIn("com final ESPN exato: 1",msg)
        self.assertIn("Brier original",msg)
        self.assertIn("1X2",msg)
        self.assertIn("Início fixo: 01/12/2026",msg)
        self.assertEqual((self.path.read_bytes(),self.res.read_bytes()),before)

    def test_reject_modified_block_and_bad_original_1x2(self):
        a,f=_exemplo()
        a["comparador_regressao_golos_v1"]["poisson_5050"]["Under 3.5 Golos"]+=.01
        self.assertIsNone(_verificar_congelado(a))
        _save(self.path,[a]);_save(self.res,[f])
        msg=relatorio_lambda_regressao_futura(self.path)
        self.assertIn("comparador_ausente_ou_invalido:1",msg)
        b,_=_exemplo(2)
        b["original_1x2"]["Vitória Casa"]+=.01
        self.assertIsNone(_verificar_congelado(b))

    def test_reject_result_conflicts_without_selecting_first(self):
        a,f=_exemplo()
        _save(self.path,[a])
        _save(self.res,[f,dict(f,golos_casa=6)])
        msg=relatorio_lambda_regressao_futura(self.path)
        self.assertIn("espn_conflito:1",msg)
        self.assertIn("com final ESPN exato: 0",msg)

    def test_missing_final_and_duplicate_count_separately(self):
        a,f=_exemplo()
        _save(self.path,[a,a])
        msg=relatorio_lambda_regressao_futura(self.path)
        self.assertIn("Previsões novas válidas pré-jogo: 1",msg)
        self.assertIn("sem final: 1",msg)
        self.assertIn("duplicado:1",msg)

    def test_minimums_no_early_promotion(self):
        a,f=_exemplo()
        _save(self.path,[a]);_save(self.res,[f])
        msg=relatorio_lambda_regressao_futura(self.path)
        self.assertIn("jogos: 1/200",msg)
        self.assertIn("dias",msg)
        self.assertIn("RECOLHA: mínimos não atingidos",msg)
        self.assertIn("Sem promoção automática",msg)

    def test_200_20_days_can_report_confidence_but_not_promote(self):
        kickoff=datetime(2026,12,1,18,tzinfo=timezone.utc)
        snaps=[];finals=[]
        for i in range(200):
            a,f=_exemplo(i+1,kickoff=kickoff+timedelta(days=i//10),
                          gc=i%4,gf=(i//3)%3)
            snaps.append(a);finals.append(f)
        _save(self.path,snaps);_save(self.res,finals)
        msg=relatorio_lambda_regressao_futura(self.path)
        self.assertIn("jogos: 200/200",msg)
        self.assertIn("20/20",msg)
        self.assertIn("IC95%",msg)
        self.assertIn("Sem promoção automática",msg)

    def test_owner_only_command(self):
        a,f=_exemplo()
        _save(self.path,[a]);_save(self.res,[f])
        bot=BotPremiumDiarioCompeticoes.__new__(BotPremiumDiarioCompeticoes)
        bot.previsoes=Mock(path=self.root/"previsoes.json")
        bot.owner_id=bot.chat_id=55
        bot.username=None
        bot.enviar_mensagem=Mock()
        bot.processar_comando(54,"/lambda_regressao_futura",user_id=54)
        bot.processar_comando(55,"/lambda_regressao_futura",user_id=54)
        bot.enviar_mensagem.assert_not_called()
        bot.processar_comando(55,"/lambda_regressao_futura",user_id=55)
        bot.enviar_mensagem.assert_called_once()
        self.assertIn("LAMBDA 50/50",bot.enviar_mensagem.call_args.args[1])


if __name__=="__main__":
    unittest.main()
