"""Historical goals backtest must not leak into prospective NB2 validation."""
import json
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import Mock, patch

from estatisticas_espn import EstatisticasESPN
from lambda_backtest_historico_shadow import (
    _amostra_historica, _poisson_total, _negative_binomial_total,
    relatorio_lambda_backtest,
)
from lambda_prospectivo_shadow import criar_registo
from main_competicoes import BotPremiumDiarioCompeticoes


def cria(i=1, kickoff=None, capture=None, gc=2, gf=1, liga="eng.1"):
    kickoff = kickoff or datetime(2026, 11, 29, 19, tzinfo=timezone.utc)
    captura = capture or kickoff - timedelta(hours=5)
    lc,lf=1.30,1.40
    jogo={
        "id":700_000+i,"timestamp":kickoff.timestamp(),
        "casa_id":500+i, "fora_id":1000+i,
        "casa":"Casa "+str(i), "fora":"Fora "+str(i),
        "liga_codigo":liga,
    }
    analise={
        "jogo":jogo, "liga_codigo":liga, "lambda_casa":lc,
        "lambda_fora":lf, "media_liga_casa":1.55,
        "media_liga_fora":1.45,
        "probabilidades":EstatisticasESPN._probabilidades(lc,lf),
    }
    r=criar_registo(analise)
    r["capturado_em_utc"]=captura.isoformat()
    # Histórico antigo não tinha os golos pré-registados.
    r.pop("comparador_golos_v1",None)
    result={
        "versao":1, "chave":r["chave"], "jogo":r["jogo"],
        "liga_codigo":liga,"golos_casa":gc,"golos_fora":gf,
        "fonte":"ESPN_STATUS_FINAL",
    }
    return r,result


def gravar(path, data):
    path.write_text("".join(json.dumps(r,ensure_ascii=False)+"\n" for r in data),encoding="utf-8")


class HistoricoGoalsTests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name)
        self.path=self.root/"lambda_prospectivo_shadow.jsonl"
        self.res=self.root/"lambda_prospectivo_resultados.jsonl"

    def test_sem_snpashots_nao_calcula_metricas(self):
        msg=relatorio_lambda_backtest(self.path)
        self.assertIn("Ficheiro Lambda ausente",msg)
        self.assertNotIn("Brier 0.",msg)

    def test_poisson_total_coincide_com_distribuicao_de_golos(self):
        p=_poisson_total(2.7)
        nb=_negative_binomial_total(2.7)
        self.assertAlmostEqual(p["Under 2.5 Golos"]+p["Over 2.5 Golos"],1.)
        self.assertAlmostEqual(nb["Under 2.5 Golos"]+nb["Over 2.5 Golos"],1.)
        self.assertLess(nb["Under 3.5 Golos"],p["Under 3.5 Golos"])

    def test_analisa_anteriores_sem_modificar_historico(self):
        a,final=cria()
        gravar(self.path,[a])
        gravar(self.res,[final])
        antes=(self.path.read_bytes(),self.res.read_bytes())
        with patch("requests.sessions.Session.get",side_effect=AssertionError("HTTP proibido")):
            msg=relatorio_lambda_backtest(self.path)
        self.assertIn("finais ESPN exatos 1",msg)
        self.assertIn("Poisson original",msg)
        self.assertIn("NB2 α=0,25",msg)
        self.assertIn("Poisson λ×1,10",msg)
        self.assertIn("Erro quadrático médio",msg)
        self.assertIn("não",msg.lower())
        self.assertNotIn("requer revisão humana e nova validação",msg)
        self.assertEqual((self.path.read_bytes(),self.res.read_bytes()),antes)

    def test_corte_exclui_previsoes_novas_e_antigas_tardias(self):
        antigo,fa=cria(1)
        novo,fn=cria(2,kickoff=datetime(2026,11,30,18,tzinfo=timezone.utc),
                       capture=datetime(2026,11,30,9,10,tzinfo=timezone.utc))
        anterior_mas_captura_tardia,ft=cria(
            3,kickoff=datetime(2026,11,30,8,50,tzinfo=timezone.utc),
            capture=datetime(2026,11,30,8,55,tzinfo=timezone.utc))
        gravar(self.path,[antigo,novo,anterior_mas_captura_tardia])
        gravar(self.res,[fa,fn,ft])
        msg=relatorio_lambda_backtest(self.path)
        self.assertIn("finais ESPN exatos 1",msg)
        self.assertIn("30/11/2026 09:00",msg)

    def test_sem_final_nao_inventa_resultado(self):
        a,final=cria()
        gravar(self.path,[a])
        msg=relatorio_lambda_backtest(self.path)
        self.assertIn("por confirmar 1",msg)
        self.assertIn("Sem dados históricos ESPN confirmados",msg)

    def test_conflito_de_placar_excluido(self):
        a,final=cria()
        gravar(self.path,[a])
        gravar(self.res,[final,dict(final,golos_casa=6)])
        msg=relatorio_lambda_backtest(self.path)
        self.assertIn("resultado_conflitante=1",msg)
        self.assertIn("finais ESPN exatos 0",msg)

    def test_deduplicados_sao_contados_uma_vez(self):
        a,final=cria()
        gravar(self.path,[a,a])
        gravar(self.res,[final])
        msg=relatorio_lambda_backtest(self.path)
        self.assertIn("duplicado=1",msg)
        self.assertIn("finais ESPN exatos 1",msg)

    def test_lambda_inconsistente_com_1x2_e_rejeitado(self):
        a,final=cria()
        a["lambda_casa"]=3.
        gravar(self.path,[a])
        gravar(self.res,[final])
        msg=relatorio_lambda_backtest(self.path)
        self.assertIn("lambda_nao_conciliado=1",msg)
        self.assertIn("finais ESPN exatos 0",msg)

    def test_regras_holdout_necessitam_dias_e_jogos_suficientes(self):
        a,final=cria()
        gravar(self.path,[a])
        gravar(self.res,[final])
        msg=relatorio_lambda_backtest(self.path)
        self.assertIn("HOLDOUT temporal exploratório: indisponível",msg)
        self.assertIn("IC não calculado",msg)

    def test_holdout_cronologico_sem_treinar_candidato(self):
        base=datetime(2026,10,26,18,tzinfo=timezone.utc)
        snapshots=[]
        finais=[]
        for i in range(120):
            a,f=cria(i+1,kickoff=base+timedelta(days=i//10),
                    gc=1 if i%2 else 4,gf=1)
            snapshots.append(a);finais.append(f)
        gravar(self.path,snapshots)
        gravar(self.res,finais)
        msg=relatorio_lambda_backtest(self.path)
        self.assertIn("finais ESPN exatos 120",msg)
        self.assertIn("HOLDOUT diagnóstico por data",msg)
        self.assertIn("IC exploratório",msg)
        self.assertIn("não é mudança de produção",msg.lower())

    def test_owner_only_no_http(self):
        a,final=cria()
        gravar(self.path,[a]);gravar(self.res,[final])
        bot=BotPremiumDiarioCompeticoes.__new__(BotPremiumDiarioCompeticoes)
        bot.previsoes=Mock(path=self.root/"previsoes.json")
        bot.owner_id=bot.chat_id=55
        bot.username=None
        bot.enviar_mensagem=Mock()
        bot.processar_comando(54,"/lambda_backtest",user_id=54)
        bot.processar_comando(55,"/lambda_backtest",user_id=54)
        bot.enviar_mensagem.assert_not_called()
        bot.processar_comando(55,"/lambda_backtest",user_id=55)
        bot.enviar_mensagem.assert_called_once()
        self.assertIn("BACKTEST HISTÓRICO",bot.enviar_mensagem.call_args.args[1])


if __name__=="__main__":
    unittest.main()
