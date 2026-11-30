"""V1.4 golos NB2: candidato congelado, gate futuro e integridade, sem APIs."""
import copy
import json
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import Mock, patch

from estatisticas_espn import EstatisticasESPN
from lambda_golos_nb_shadow import (
    ALPHA, INICIO, META_DIAS, META_JOGOS, MERCADOS, VERSAO,
    _verificar_congelado, congelar_comparador, relatorio_lambda_golos_nb,
)
from lambda_prospectivo_shadow import criar_registo, guardar_registos
from main_competicoes import BotPremiumDiarioCompeticoes


def exemplo(i=1, dia=1, golos=(1, 1), capture=None, k=None):
    inicio = datetime(2026, 12, 1, 18, tzinfo=timezone.utc) + timedelta(days=dia-1)
    j = {"id": 400_000+i, "timestamp": inicio.timestamp(),
         "casa_id": 100+i, "fora_id": 800+i,
         "casa": f"Casa{i}", "fora": f"Fora{i}", "liga_codigo": "eng.1"}
    p = EstatisticasESPN._probabilidades(1.3, 1.4)
    analise = {
        "jogo": j, "liga_codigo": "eng.1",
        "lambda_casa": 1.3, "lambda_fora": 1.4,
        "media_liga_casa": 1.6, "media_liga_fora": 1.4,
        "probabilidades": p,
    }
    rec = criar_registo(analise)
    rec["capturado_em_utc"] = capture or (inicio - timedelta(hours=4)).isoformat()
    result = {
        "versao": 1, "chave": rec["chave"],
        "jogo": rec["jogo"], "liga_codigo": rec["liga_codigo"],
        "golos_casa": golos[0], "golos_fora": golos[1],
        "fonte": "ESPN_STATUS_FINAL",
    }
    return rec, result


def salvar(path, rows):
    path.write_text("".join(json.dumps(x, ensure_ascii=False) + "\n" for x in rows), encoding="utf-8")


class GoloNBShadowTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.path = self.root / "lambda_prospectivo_shadow.jsonl"
        self.res = self.root / "lambda_prospectivo_resultados.jsonl"

    def test_formula_shrink_e_candidato_deterministico(self):
        p = EstatisticasESPN._probabilidades(1.3, 1.4)
        congelado = congelar_comparador(1.3, 1.4, p)
        self.assertEqual(congelado["versao"], VERSAO)
        self.assertEqual(congelado["alpha"], ALPHA)
        self.assertAlmostEqual(congelado["lambda_total"], 2.7)
        self.assertLess(congelado["nb"]["Under 3.5 Golos"],
                        congelado["poisson"]["Under 3.5 Golos"])
        for tipo in ("poisson", "nb"):
            self.assertAlmostEqual(congelado[tipo]["Under 2.5 Golos"] +
                                   congelado[tipo]["Over 2.5 Golos"], 1.)
            self.assertLess(congelado[tipo]["Under 2.5 Golos"],
                            congelado[tipo]["Under 3.5 Golos"])
        self.assertAlmostEqual(congelado["poisson"]["Under 3.5 Golos"],
                               .50 + .80*(p["Under 3.5 Golos"]-.50))

    def test_congelamento_nao_altera_1x2_ou_registos_anteriores(self):
        a, _ = exemplo()
        comp = a["comparador_golos_v1"]
        self.assertIsNotNone(_verificar_congelado(a))
        self.assertEqual(set(comp["poisson"]), set(MERCADOS))
        self.assertEqual(set(comp["nb"]), set(MERCADOS))
        orig = EstatisticasESPN._probabilidades(1.3,1.4)
        for mercado in ("Vitória Casa", "Empate", "Vitória Fora"):
            self.assertAlmostEqual(a["original_1x2"][mercado], orig[mercado])
        analise = {
            "jogo": dict(a["jogo"]), "liga_codigo": "eng.1",
            "lambda_casa":1.3, "lambda_fora":1.4, "media_liga_casa":1.6,
            "media_liga_fora":1.4,
            "probabilidades":{"Vitória Casa":.2, "Empate":.3, "Vitória Fora":.5},
        }
        no_goals = criar_registo(analise)
        self.assertNotIn("comparador_golos_v1", no_goals)
        antigo = copy.deepcopy(a)
        self.assertEqual(guardar_registos(self.path, [analise]), 1)
        self.assertEqual(guardar_registos(self.path, [analise]), 0)
        self.assertEqual(a, antigo)

    def test_candidato_rejeita_probabilidades_incoerentes_e_valores_invalidos(self):
        p = EstatisticasESPN._probabilidades(1.3, 1.4)
        self.assertIsNone(congelar_comparador(-1, 1.4, p))
        self.assertIsNone(congelar_comparador(True, 1.4, p))
        self.assertIsNone(congelar_comparador(1.3, float("nan"), p))
        alterado = dict(p)
        alterado["Under 3.5 Golos"] = .01
        self.assertIsNone(congelar_comparador(1.3, 1.4, alterado))
        a, _ = exemplo()
        for value in (float("nan"), True, -0.5):
            c = copy.deepcopy(a)
            c["comparador_golos_v1"]["nb"]["Under 3.5 Golos"] = value
            self.assertIsNone(_verificar_congelado(c))
        c = copy.deepcopy(a)
        c["comparador_golos_v1"]["versao"] = "posthoc"
        self.assertIsNone(_verificar_congelado(c))
        c = copy.deepcopy(a)
        c["original_1x2"]["Vitória Casa"] += 0.02
        self.assertIsNone(_verificar_congelado(c))
        c = copy.deepcopy(a)
        c["comparador_golos_v1"]["lambda_total"] = float("nan")
        self.assertIsNone(_verificar_congelado(c))

    def test_futuro_sem_finais_e_sem_io_externo(self):
        a, _ = exemplo()
        salvar(self.path, [a])
        antes = self.path.read_bytes()
        with patch("requests.sessions.Session.get", side_effect=AssertionError("HTTP proibido")):
            texto = relatorio_lambda_golos_nb(self.path)
        self.assertIn("Previsões novas válidas pré-jogo: 1", texto)
        self.assertIn("com final ESPN exato: 0", texto)
        self.assertIn("RECOLHA", texto)
        self.assertNotIn("Brier Poisson", texto)
        self.assertEqual(self.path.read_bytes(), antes)
        self.assertFalse(self.res.exists())

    def test_com_final_espn_compara_os_mesmos_jogos(self):
        a, final = exemplo(golos=(3,2))
        salvar(self.path, [a])
        salvar(self.res, [final])
        texto = relatorio_lambda_golos_nb(self.path)
        self.assertIn("com final ESPN exato: 1", texto)
        self.assertIn("Brier Poisson", texto)
        self.assertIn("Under 3.5 Golos: n=1", texto)
        self.assertIn("Golos totais: λ médio 2.70 | reais 5.00", texto)
        self.assertIn("RECOLHA", texto)
        self.assertIn("Sem odds nem ROI", texto)

    def test_corte_2026_11_30_09h_e_snapshot_tem_de_ser_pregame(self):
        bom, fb = exemplo(1)
        anterior, fa = exemplo(2, capture="2026-11-30T08:59:00+00:00")
        late, fl = exemplo(3, capture="2026-12-01T23:59:00+00:00")
        sem_candidato, fs = exemplo(4)
        del sem_candidato["comparador_golos_v1"]
        salvar(self.path, [anterior, late, sem_candidato, bom, bom])
        salvar(self.res, [fa, fl, fs, fb])
        texto = relatorio_lambda_golos_nb(self.path)
        self.assertIn("com final ESPN exato: 1", texto)
        self.assertIn("duplicado:1", texto)
        self.assertIn("captura_tardia:1", texto)
        self.assertIn("sem_candidato_original_valido:1", texto)

    def test_inicio_dia_30_novembro_apos_9am_e_valido(self):
        p, final = exemplo()
        inicio = datetime(2026, 11, 30, 18, tzinfo=timezone.utc)
        p["jogo"]["timestamp"] = inicio.timestamp()
        final["jogo"]["timestamp"] = inicio.timestamp()
        p["capturado_em_utc"] = "2026-11-30T09:05:00+00:00"
        salvar(self.path, [p])
        salvar(self.res, [final])
        report = relatorio_lambda_golos_nb(self.path)
        self.assertIn("com final ESPN exato: 1", report)
        self.assertIn("Início emendado: 30/11/2026 09:00", report)

    def test_conflitos_espn_excluidos_sem_aceitar_primeiro(self):
        a, f = exemplo()
        alterado = dict(f, golos_casa=6)
        salvar(self.path, [a])
        salvar(self.res, [f, alterado])
        texto = relatorio_lambda_golos_nb(self.path)
        self.assertIn("final_espn_conflitante:1", texto)
        self.assertIn("com final ESPN exato: 0", texto)

    def test_meta_200_20_dias_e_bootstrap_apenas_depois(self):
        self.assertEqual(META_JOGOS, 200)
        self.assertEqual(META_DIAS, 20)
        a, f = [], []
        for i in range(200):
            p, final = exemplo(i+1, 1+i//10, (0,0) if i%2 else (3,1))
            a.append(p)
            f.append(final)
        salvar(self.path, a)
        salvar(self.res, f)
        report = relatorio_lambda_golos_nb(self.path)
        self.assertIn("Dias com final: 20/20 | jogos: 200/200", report)
        self.assertIn("IC95% Δ Under3.5 dia (20)", report)
        self.assertIn("dia×liga (20)", report)
        self.assertIn("requer revisão humana", report) if "Menor Brier em ambas" in report else self.assertIn("Superioridade NÃO confirmada", report)
        self.assertIn("Sem promoção automática", report)

    def test_acesso_owner_bloqueia_outros_utilizadores(self):
        a, f = exemplo()
        salvar(self.path, [a])
        salvar(self.res, [f])
        bot = BotPremiumDiarioCompeticoes.__new__(BotPremiumDiarioCompeticoes)
        bot.previsoes = Mock(path=self.root / "previsoes.json")
        bot.owner_id = bot.chat_id = 55
        bot.username = None
        bot.enviar_mensagem = Mock()
        bot.processar_comando(54, "/lambda_golos_nb", user_id=54)
        bot.processar_comando(55, "/lambda_golos_nb", user_id=54)
        bot.enviar_mensagem.assert_not_called()
        bot.processar_comando(55, "/lambda_golos_nb", user_id=55)
        bot.enviar_mensagem.assert_called_once()
        self.assertIn("POISSON VS NB2", bot.enviar_mensagem.call_args.args[1])


if __name__ == "__main__":
    unittest.main()
