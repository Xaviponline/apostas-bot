"""Regressão para a auditoria exploratória Lambda de mercados de golos."""
import copy
import json
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from estatisticas_espn import EstatisticasESPN
from lambda_golos_shadow import relatorio_lambda_golos
from main_competicoes import BotPremiumDiarioCompeticoes

MER = ("Vitória Casa", "Empate", "Vitória Fora")


def snapshot(jid, *, day=28, hour=19, minute_offset=-60, lc=1.5, lf=1.3,
             liga="eng.2", casa="Equipa Casa", fora="Equipa Fora"):
    inicio = datetime(2026, 11, day, hour, tzinfo=timezone.utc)
    jogo = {
        "id": jid, "timestamp": inicio.timestamp(),
        "casa_id": jid + 100, "fora_id": jid + 200,
        "casa": casa, "fora": fora,
    }
    probs = EstatisticasESPN._probabilidades(lc, lf)
    return {
        "versao": 1, "capturado_em_utc": (inicio + timedelta(minutes=minute_offset)).isoformat(),
        "liga_codigo": liga, "jogo": jogo,
        "chave": f"{liga}|{jid}|{inicio.timestamp()}|{jid + 100}|{jid + 200}",
        "lambda_casa": lc, "lambda_fora": lf,
        "original_1x2": {m: probs[m] for m in MER},
        "alternativa_1x2": {m: probs[m] for m in MER},
    }


def final(reg, casa=1, fora=1):
    return {
        "chave": reg["chave"], "jogo": reg["jogo"],
        "liga_codigo": reg["liga_codigo"],
        "golos_casa": casa, "golos_fora": fora,
        "fonte": "ESPN_STATUS_FINAL",
    }


def guardar(path, records):
    path.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in records),
                    encoding="utf-8")


class LambdaGolosShadowTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "lambda_prospectivo_shadow.jsonl"
        self.res = self.path.with_name("lambda_prospectivo_resultados.jsonl")

    def test_sem_ficheiro_nada_inventa(self):
        msg = relatorio_lambda_golos(self.path)
        self.assertIn("Ficheiro Lambda ainda não disponível", msg)

    def test_tres_mercados_usam_mesmos_finais_sem_odds(self):
        a = snapshot(1)
        b = snapshot(2, day=29)
        guardar(self.path, [a, b])
        guardar(self.res, [final(a, 2, 0), final(b, 3, 1)])
        old = self.path.read_bytes(), self.res.read_bytes()
        with patch("requests.sessions.Session.get", side_effect=AssertionError("HTTP proibido")):
            with patch("lambda_golos_shadow.Path.write_text", side_effect=AssertionError("Escrita proibida")):
                msg = relatorio_lambda_golos(self.path)
        self.assertEqual(old, (self.path.read_bytes(), self.res.read_bytes()))
        self.assertIn("pré-jogo válidas: 2 | finais ESPN exatos: 2 | sem final: 0", msg)
        self.assertIn("Under 2.5 Golos: n=2 | previsto V1.2", msg)
        self.assertIn("Under 3.5 Golos: n=2 | previsto V1.2", msg)
        self.assertIn("Over 2.5 Golos: n=2 | previsto V1.2", msg)
        for mercado in ("Under 2.5 Golos", "Under 3.5 Golos", "Over 2.5 Golos"):
            linha = next(x for x in msg.splitlines() if x.startswith(f"• {mercado}:"))
            self.assertIn("real 50,0%", linha)
        self.assertIn("NÃO foram picks de golos pré-registadas", msg)
        self.assertIn("Sem odds nem ROI", msg)

    def test_corte_tardias_duplicados_conflitos_e_finais_nao_autenticados(self):
        antigo = snapshot(10, day=27)
        precoce = snapshot(11, day=28, hour=0)  # captura anterior ao corte
        tardio = snapshot(12, minute_offset=5)
        certo = snapshot(13)
        conflito = snapshot(14, day=29)
        sem_final = snapshot(15, day=30)
        sem_espn = snapshot(16, day=30)
        guardar(self.path, [antigo, precoce, tardio, certo, conflito,
                            sem_final, sem_espn, certo])
        falsificado = final(sem_espn)
        falsificado["fonte"] = "OUTRA_FONTE"
        guardar(self.res, [final(antigo), final(precoce), final(tardio),
                          final(certo), final(conflito, 1, 0),
                          final(conflito, 0, 1), falsificado])
        msg = relatorio_lambda_golos(self.path)
        self.assertIn("pré-jogo válidas: 4 | finais ESPN exatos: 1 | sem final: 2", msg)
        self.assertIn("final_conflitante=1", msg)
        self.assertIn("captura_tardia=1", msg)
        self.assertIn("duplicado=1", msg)
        self.assertIn("anterior_corte=2", msg)

    def test_poisson_inconsistente_nao_gera_mercados(self):
        s = snapshot(20)
        s["original_1x2"]["Vitória Casa"] -= .1
        s["original_1x2"]["Empate"] += .1  # preserva soma 1, mas diverge do Poisson
        guardar(self.path, [s])
        guardar(self.res, [final(s)])
        msg = relatorio_lambda_golos(self.path)
        self.assertIn("lambda_ou_poisson_divergente=1", msg)
        self.assertIn("finais ESPN exatos: 0", msg)
        self.assertNotIn("CALIBRAÇÃO POR MERCADO", msg)

    def test_ligas_com_minimo_e_overlay_value_exato(self):
        itens = [snapshot(i + 100, day=28, liga="swe.1") for i in range(10)]
        guardar(self.path, itens)
        guardar(self.res, [final(r, 2, 1) for r in itens])
        escolhido = itens[0]
        p = {
            "event_id": escolhido["jogo"]["id"], "timestamp_jogo": escolhido["jogo"]["timestamp"],
            "casa": escolhido["jogo"]["casa"], "fora": escolhido["jogo"]["fora"],
            "mercado": "Under 3.5 Golos",
            "diagnostico_modelo": {"liga_codigo": escolhido["liga_codigo"]},
        }
        registo = SimpleNamespace(
            dados={"previsoes": [p]},
            metricas_v13_comercial=lambda: {"coorte": [{"snapshot": 1}]},
        )
        msg = relatorio_lambda_golos(self.path, registo)
        self.assertIn("swe.1 n=10", msg)
        self.assertIn("CRUZAMENTO COM VALUE V1.3: 1 pares", msg)
        self.assertIn("Under 3.5 Golos VALUE n=1:", msg)
        p_errado = copy.deepcopy(p)
        p_errado["casa"] = "Outro clube"
        registo.dados["previsoes"] = [p_errado]
        msg2 = relatorio_lambda_golos(self.path, registo)
        self.assertIn("CRUZAMENTO COM VALUE V1.3: 0 pares", msg2)
        self.assertIn("Sem sobreposição verificável", msg2)

    def test_apenas_owner_e_nenhuma_escrita(self):
        s = snapshot(222)
        guardar(self.path, [s])
        bot = BotPremiumDiarioCompeticoes.__new__(BotPremiumDiarioCompeticoes)
        bot.owner_id = bot.chat_id = 23
        bot.username = None
        bot.previsoes = SimpleNamespace(
            path=self.path.with_name("previsoes_premium.json"),
            dados={"previsoes": []},
            metricas_v13_comercial=lambda: {"coorte": []},
        )
        bot.enviar_mensagem = Mock()
        original = self.path.read_bytes()
        with patch("requests.sessions.Session.get", side_effect=AssertionError("HTTP proibido")):
            bot.processar_comando(24, "/lambda_golos", user_id=24)
            bot.processar_comando(23, "/lambda_golos", user_id=24)
            bot.enviar_mensagem.assert_not_called()
            bot.processar_comando(23, "/lambda_golos", user_id=23)
            bot.enviar_mensagem.assert_called_once()
            self.assertIn("LAMBDA GOLOS", bot.enviar_mensagem.call_args.args[1])
        self.assertEqual(original, self.path.read_bytes())


if __name__ == "__main__":
    unittest.main()
