"""Auditoria Under3.5: apenas telemetria congelada da coorte fixa V1.3."""
import copy
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from main_competicoes import BotPremiumDiarioCompeticoes
from v14_under35_shadow import relatorio_v14_under35


def registo(quantidade=3, faltas=False):
    ps, es = [], []
    for i in range(quantidade):
        ganhou = (i % 3 == 0)
        indice = 208 + i
        p = {
            "modelo_versao": "V1.2",
            "mercado": "Under 3.5 Golos",
            "data_jogo": "2026-10-21",
            "casa": f"Casa{i}", "fora": f"Fora{i}",
            "liga": "UEFA Champions League",
            "probabilidade": .68, "probabilidade_bruta": .725,
            "qualidade": 100,
            "resultado_binario": 1 if ganhou else 0,
            "golos_casa": 1 if ganhou else 3,
            "golos_fora": 1 if ganhou else 2,
            "diagnostico_modelo": {
                "lambda_casa": 1.2, "lambda_fora": 1.3,
                "ppg_casa": 1.5, "ppg_fora": 2.0,
                "amostra_casa": 8, "amostra_fora": 8,
                "amostra_casa_local": 4, "amostra_fora_local": 5,
                "amostra_liga": 30,
                "amostra_casa_efetiva": 4, "amostra_fora_efetiva": 5,
                "forma_fonte": "multicompeticao",
                "liga_codigo": "uefa.champions",
                "media_liga_casa": 1.3, "media_liga_fora": 1.1,
                "media_modelo_casa_gf": 1.8, "media_modelo_casa_ga": 1.2,
                "media_modelo_fora_gf": 1.5, "media_modelo_fora_ga": 1.6,
            },
        }
        if faltas:
            p["diagnostico_modelo"] = {"liga_codigo": "uefa.champions"}
            p.pop("probabilidade_bruta")
        ps.append(p)
        es.append({"snapshot": i+1, "mercado": "Under 3.5 Golos",
                   "resultado_binario": p["resultado_binario"]})
    return SimpleNamespace(
        dados={"previsoes": ps},
        metricas_v13_comercial=lambda: {
            "coorte": es, "alvo": 50, "coorte_tamanho": len(es),
            "liquidadas": len(es), "estado": "NAO_PASSOU",
        },
    )


class V14Under35Tests(unittest.TestCase):
    def test_resumo_mostra_cobertura_e_diferenca_com_pares(self):
        r = registo()
        old = copy.deepcopy(r.dados)
        with patch("requests.sessions.Session.get", side_effect=AssertionError("HTTP proibido")):
            rep = relatorio_v14_under35(r)
        self.assertIn("Under 3.5: 3 entradas", rep)
        self.assertIn("✅ 1 | ❌ 2", rep)
        self.assertIn("Lambda casa+fora: 3/3", rep)
        self.assertIn("Amostras locais casa/fora: 3/3", rep)
        self.assertIn("Origem explicitamente 'multicompeticao': 3/3", rep)
        self.assertIn("λ total 2,50 vs golos reais 2,00 (pares 1/1)", rep)
        self.assertIn("λ total 2,50 vs golos reais 5,00 (pares 2/2)", rep)
        self.assertIn("Prob. selecionada gravada (média): 68,0%", rep)
        self.assertEqual(r.dados, old)

    def test_ausencias_nao_reconstruidas_e_nao_sao_zero(self):
        r = registo(faltas=True)
        old = copy.deepcopy(r.dados)
        rep = relatorio_v14_under35(r)
        self.assertIn("Lambda casa+fora: 0/3", rep)
        self.assertIn("médias GF/GA+liga: 0/3", rep)
        self.assertIn("PPG ambos: 0/3", rep)
        self.assertIn("pares 0/1", rep)
        case = relatorio_v14_under35(r, "snapshot 1")
        self.assertIn("λ casa ? | fora ? | λ total ?", case)
        self.assertIn("Forma: não registada", case)
        self.assertEqual(r.dados, old)

    def test_detalhe_individual_so_pregame_e_placar_posjogo(self):
        r = registo()
        old = copy.deepcopy(r.dados)
        rep = relatorio_v14_under35(r, "snapshot 1")
        self.assertIn("SNAPSHOT ORIGINAL #1", rep)
        self.assertIn("golos finais 1-1", rep)
        self.assertIn("Prob. V1.2 gravada 68,0%", rep)
        self.assertIn("prob. bruta gravada 72,5%", rep)
        self.assertIn("λ casa 1,200 | fora 1,300 | λ total 2,500", rep)
        self.assertIn("PPG casa 1,500 | fora 2,000", rep)
        self.assertIn("local casa/fora: 4/5", rep)
        self.assertIn("baseline liga casa/fora 1,300/1,100", rep)
        self.assertIn("NÃO equivale a zero", rep)
        self.assertEqual(r.dados, old)

    def test_paginas_cobrem_todos_sem_duplicados(self):
        r = registo(13)
        p1 = relatorio_v14_under35(r, "1")
        p2 = relatorio_v14_under35(r, "2")
        self.assertEqual(p1.count("  λ casa "), 7)
        self.assertEqual(p2.count("  λ casa "), 6)
        self.assertIn("PÁGINA 1/2", p1)
        self.assertIn("PÁGINA 2/2", p2)
        self.assertIn("#13 ", p2)
        self.assertNotIn("#13 ", p1)
        self.assertIn("não pertence", relatorio_v14_under35(r, "208"))

    def test_reconcilia_coorte_e_exclui_outros_mercados(self):
        r = registo(2)
        r.dados["previsoes"][1]["mercado"] = "Over 2.5 Golos"
        r.metricas_v13_comercial = lambda: {
            "coorte": [{"snapshot": 1, "mercado": "Under 3.5 Golos",
                        "resultado_binario": 1},
                       {"snapshot": 2, "mercado": "Over 2.5 Golos",
                        "resultado_binario": 0}],
            "alvo": 50,
        }
        rep = relatorio_v14_under35(r)
        self.assertIn("Under 3.5: 1 entradas", rep)
        self.assertNotIn("Casa1 vs Fora1", rep)

    def test_inconsistencias_sao_bloqueadas(self):
        for modo in ("duplicate", "mismatch", "result", "goals", "index"):
            with self.subTest(modo=modo):
                r = registo(2)
                entradas = r.metricas_v13_comercial()["coorte"]
                if modo == "duplicate":
                    entradas[1]["snapshot"] = 1
                elif modo == "mismatch":
                    entradas[1]["mercado"] = "Vitória Casa"
                elif modo == "result":
                    entradas[1]["resultado_binario"] = 1
                elif modo == "goals":
                    r.dados["previsoes"][0]["golos_casa"] = 4
                elif modo == "index":
                    entradas[0]["snapshot"] = 99999
                with self.assertRaises(ValueError):
                    relatorio_v14_under35(r)

    def test_invalidos_nao_afetam_media_e_booleans_nao_aceites(self):
        r = registo(2)
        r.dados["previsoes"][0]["diagnostico_modelo"]["lambda_casa"] = True
        r.dados["previsoes"][0]["diagnostico_modelo"]["ppg_casa"] = float("nan")
        r.dados["previsoes"][1]["diagnostico_modelo"]["amostra_fora_local"] = True
        r.dados["previsoes"][1]["probabilidade"] = float("nan")
        rep = relatorio_v14_under35(r)
        self.assertIn("Lambda casa+fora: 1/2", rep)
        self.assertIn("PPG ambos: 1/2", rep)
        self.assertIn("Amostras locais casa/fora: 1/2", rep)
        self.assertIn("n=1", rep)
        self.assertIn("pares 1/2", rep)

    def test_argumento_invalido_nao_le_registo(self):
        class Toxic:
            def metricas_v13_comercial(self):
                raise AssertionError("Não consultar")
        for arg in ("x", "0", "207;rm", "-1", "3.5", "99999999"):
            self.assertIn("Formato:", relatorio_v14_under35(Toxic(), arg))

    def test_exclusivo_owner(self):
        r = registo(2)
        old = copy.deepcopy(r.dados)
        bot = BotPremiumDiarioCompeticoes.__new__(BotPremiumDiarioCompeticoes)
        bot.owner_id = bot.chat_id = 55
        bot.username = None
        bot.previsoes = r
        bot.enviar_mensagem = Mock()
        bot.processar_comando(54, "/v14_under35", user_id=54)
        bot.processar_comando(55, "/v14_under35", user_id=54)
        bot.enviar_mensagem.assert_not_called()
        bot.processar_comando(55, "/v14_under35 1", user_id=55)
        bot.enviar_mensagem.assert_called_once()
        self.assertIn("UNDER 3.5 — λ HISTÓRICO", bot.enviar_mensagem.call_args.args[1])
        self.assertEqual(r.dados, old)


if __name__ == "__main__":
    unittest.main()
