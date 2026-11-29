"""Regressões do diagnóstico read-only da única entrada pendente V1.3."""
import copy
import unittest
from datetime import datetime, timezone, timedelta
from types import SimpleNamespace
from unittest.mock import Mock, patch

from main_competicoes import BotPremiumDiarioCompeticoes
from v13_pendente_shadow import relatorio_v13_pendente


KICKOFF = datetime(2026, 11, 27, 20, tzinfo=timezone.utc)


def prev():
    return {
        "event_id": 123,
        "timestamp_jogo": KICKOFF.timestamp(),
        "data_jogo": "2026-11-27",
        "casa": "Equipa Casa", "fora": "Equipa Fora",
        "liga": "English League Championship",
        "mercado": "Under 3.5 Golos",
        "estado": "pendente", "resultado_binario": None,
        "diagnostico_modelo": {"liga_codigo": "eng.2"},
    }


def registo(p=None):
    p = prev() if p is None else p
    coorte = [{"snapshot": 1, "resultado_binario": None, "odd_entrada": 1.65}]
    return SimpleNamespace(
        dados={"previsoes": [p]},
        metricas_v13_comercial=lambda: {
            "coorte": coorte, "alvo": 50, "coorte_tamanho": 50,
            "liquidadas": 49, "pendentes": 1,
        },
    )


def espn_evento(status="STATUS_FINAL", *, state="post", completed=True,
                placar=("2", "1"), deslocamento=0):
    return {
        "id": "123",
        "date": (KICKOFF + timedelta(minutes=deslocamento)).isoformat().replace("+00:00", "Z"),
        "status": {"type": {"name": status, "state": state, "completed": completed}},
        "competitions": [{
            "competitors": [
                {"homeAway": "home", "score": placar[0],
                 "team": {"id": "11", "displayName": "Equipa Casa"}},
                {"homeAway": "away", "score": placar[1],
                 "team": {"id": "12", "displayName": "Equipa Fora"}},
            ],
        }],
    }


def sessao(events):
    reply = Mock()
    reply.json.return_value = {"events": events}
    reply.raise_for_status.return_value = None
    s = Mock()
    s.get.return_value = reply
    return s


class V13PendenteShadowTests(unittest.TestCase):
    def test_identifica_entrada_sem_http_nem_mutacao(self):
        r = registo()
        antes = copy.deepcopy(r.dados)
        with patch("requests.sessions.Session.get", side_effect=AssertionError("HTTP proibido")):
            msg = relatorio_v13_pendente(r)
        self.assertIn("Snapshot #1 | ESPN event_id 123", msg)
        self.assertIn("Equipa Casa vs Equipa Fora", msg)
        self.assertIn("Under 3.5 Golos | odd VALUE inicial @1,65", msg)
        self.assertIn("49 | pendentes 1", msg)
        self.assertIn("Pedidos ESPN nesta consulta: 0", msg)
        self.assertEqual(r.dados, antes)

    def test_verificar_final_exato_so_informativo(self):
        r = registo()
        antes = copy.deepcopy(r.dados)
        s = sessao([espn_evento()])
        msg = relatorio_v13_pendente(r, "verificar", sessao=s)
        s.get.assert_called_once()
        self.assertEqual(s.get.call_args.kwargs["params"]["dates"], "20261127")
        self.assertIn("/eng.2/scoreboard", s.get.call_args.args[0])
        self.assertIn("Placar regulamentar ESPN: 2-1", msg)
        self.assertIn("NÃO é liquidação oficial", msg)
        self.assertEqual(r.dados, antes)

    def test_adiamento_espn_nao_liquida(self):
        r = registo()
        s = sessao([espn_evento("STATUS_POSTPONED", state="post",
                               completed=False, placar=(None, None))])
        msg = relatorio_v13_pendente(r, "verificar", sessao=s)
        self.assertIn("STATUS_POSTPONED", msg)
        self.assertNotIn("Placar regulamentar ESPN", msg)
        self.assertIsNone(r.dados["previsoes"][0]["resultado_binario"])

    def test_id_ausente_e_kickoff_divergente_bloqueiam_placar(self):
        r = registo()
        msg = relatorio_v13_pendente(r, "verificar", sessao=sessao([]))
        self.assertIn("0 correspondências", msg)
        msg2 = relatorio_v13_pendente(r, "verificar",
                                     sessao=sessao([espn_evento(deslocamento=30)]))
        self.assertIn("Hora de início ESPN diferente", msg2)
        self.assertNotIn("Placar regulamentar ESPN", msg2)

    def test_sem_liga_nao_adivinha_ou_consulta(self):
        p = prev()
        p["liga"] = "Liga desconhecida"
        p["diagnostico_modelo"] = {}
        s = sessao([espn_evento()])
        msg = relatorio_v13_pendente(registo(p), "verificar", sessao=s)
        self.assertIn("Falta liga/data/ID seguro", msg)
        s.get.assert_not_called()

    def test_falha_http_falha_fechado(self):
        import requests
        s = Mock()
        s.get.side_effect = requests.Timeout("timeout")
        r = registo()
        msg = relatorio_v13_pendente(r, "verificar", sessao=s)
        self.assertIn("indisponível (Timeout)", msg)
        self.assertEqual(r.dados["previsoes"][0]["estado"], "pendente")

    def test_sem_pendentes_e_argumentos_invalidos(self):
        r = registo()
        r.metricas_v13_comercial = lambda: {
            "coorte": [{"snapshot": 1, "resultado_binario": 1}],
            "alvo": 50, "coorte_tamanho": 50, "liquidadas": 50, "pendentes": 0,
        }
        self.assertIn("Nenhuma entrada pendente", relatorio_v13_pendente(r))
        self.assertIn("Formato:", relatorio_v13_pendente(r, "executar"))

    def test_comando_restrito_ao_owner(self):
        r = registo()
        bot = BotPremiumDiarioCompeticoes.__new__(BotPremiumDiarioCompeticoes)
        bot.owner_id = bot.chat_id = 23
        bot.username = None
        bot.previsoes = r
        bot.session = sessao([espn_evento()])
        bot.enviar_mensagem = Mock()
        bot.processar_comando(24, "/v13_pendente verificar", user_id=24)
        bot.processar_comando(23, "/v13_pendente verificar", user_id=24)
        bot.enviar_mensagem.assert_not_called()
        bot.processar_comando(23, "/v13_pendente verificar", user_id=23)
        bot.enviar_mensagem.assert_called_once()
        bot.session.get.assert_called_once()
        self.assertIn("Placar regulamentar ESPN",
                      bot.enviar_mensagem.call_args.args[1])


if __name__ == "__main__":
    unittest.main()
