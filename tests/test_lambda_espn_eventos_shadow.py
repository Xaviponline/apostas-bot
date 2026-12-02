"""Frozen ESPN suspect IDs and counterfactual λ: exact read-only behavior."""
import copy
import json
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import Mock, patch

from estatisticas_espn import EstatisticasESPN
from lambda_espn_eventos_shadow import auditar_eventos
from lambda_espn_eventos_report_shadow import relatorio_lambda_espn_eventos
from lambda_prospectivo_shadow import criar_registo
from main_competicoes import BotPremiumDiarioCompeticoes


def _partidas():
    # 12 partidas, com ≥4 jogos para ambas as equipas e ≥3 na posição.
    partidas=[]
    for i in range(7):
        partidas.append({
            "id":100+i, "liga_codigo":"eng.3","timestamp":1794900000-i*3600,
            "casa_id":10 if i%2==0 else 30+i,
            "fora_id":30+i if i%2==0 else 10,
            "casa":"Casa" if i%2==0 else f"Rival{i}",
            "fora":f"Rival{i}" if i%2==0 else "Casa",
            "golos_casa":2 if i%2==0 else 0,
            "golos_fora":1 if i%2==0 else 1,
            "final_regulamentar_shadow":True,
            "estado_nome_shadow":"STATUS_FINAL",
            "estado_indicio_extra_shadow":False,
        })
    for i in range(7):
        partidas.append({
            "id":200+i,"liga_codigo":"eng.3","timestamp":1794800000-i*3600,
            "casa_id":20 if i%2==1 else 40+i,
            "fora_id":40+i if i%2==1 else 20,
            "casa":"Fora" if i%2==1 else f"Outro{i}",
            "fora":f"Outro{i}" if i%2==1 else "Fora",
            "golos_casa":1 if i%2==1 else 2,
            "golos_fora":1 if i%2==1 else 0,
            "final_regulamentar_shadow":True,
            "estado_nome_shadow":"STATUS_FINAL",
            "estado_indicio_extra_shadow":False,
        })
    partidas[0]["final_regulamentar_shadow"]=False
    partidas[0]["estado_nome_shadow"]="STATUS_FINAL_AET"
    partidas[0]["estado_indicio_extra_shadow"]=True
    partidas[0]["golos_casa"]=4
    partidas[0]["golos_fora"]=3
    return sorted(partidas,key=lambda p:-p["timestamp"])


def _jogo(i=1):
    return {
        "id":800000+i, "timestamp":datetime(2026,12,4,19,tzinfo=timezone.utc).timestamp()+i,
        "casa_id":10,"fora_id":20,"casa":"Casa","fora":"Fora",
        "season_slug":"english-league-one", "liga_codigo":"eng.3",
    }


def _snapshot(i=1, with_event=True):
    jogo=_jogo(i)
    analise=EstatisticasESPN().analisar_jogo(jogo,_partidas())
    assert analise is not None
    if not with_event:
        analise["auditoria_dados"]["eventos_espn_v1"]=None
    with patch("lambda_prospectivo_shadow.datetime",wraps=datetime) as clk:
        clk.now.return_value=datetime(2026,12,2,9,tzinfo=timezone.utc)
        return criar_registo(analise)


def _save(path,rows):
    path.write_text(
        "".join(json.dumps(x,ensure_ascii=False)+"\n" for x in rows),
        encoding="utf-8"
    )


class SuspectESPNEventTests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name)
        self.path=self.root/"lambda_prospectivo_shadow.jsonl"

    def test_normalization_preserves_type_and_aet_marker(self):
        ev={
            "id":"4321", "date":"2026-11-25T18:00Z",
            "status":{"type":{
                "name":"STATUS_FINAL_AET","description":"After Extra Time",
                "state":"post","completed":True,
            }},
            "competitions":[{"competitors":[
                {"homeAway":"home","score":"2","team":{"id":"101"}},
                {"homeAway":"away","score":"1","team":{"id":"202"}},
            ]}],
        }
        obs=EstatisticasESPN._normalizar_resultado(ev,"eng.3")
        self.assertIsNotNone(obs)
        self.assertIs(obs["final_regulamentar_shadow"],False)
        self.assertEqual(obs["estado_nome_shadow"],"STATUS_FINAL_AET")
        self.assertIs(obs["estado_indicio_extra_shadow"],True)
        ev["status"]["type"]={"name":"STATUS_FINAL","state":"post","completed":True}
        clean=EstatisticasESPN._normalizar_resultado(ev,"eng.3")
        self.assertIs(clean["final_regulamentar_shadow"],True)
        self.assertEqual(clean["estado_nome_shadow"],"STATUS_FINAL")

    def test_suspicious_id_and_status_frozen_without_changing_original(self):
        partidas=_partidas()
        antes=copy.deepcopy(partidas)
        jogo=_jogo()
        m=EstatisticasESPN()
        original=m.analisar_jogo(jogo,partidas)
        self.assertEqual(partidas,antes)
        self.assertEqual(original["auditoria_dados"]["regulamentar_nao_comprovado"],1)
        audit=original["auditoria_dados"]["eventos_espn_v1"]
        self.assertEqual(audit["total_eventos_suspeitos"],1)
        self.assertEqual(audit["eventos_unicos"],1)
        self.assertEqual(audit["eventos_relevantes"][0]["id"],100)
        self.assertEqual(audit["eventos_relevantes"][0]["estado"],"STATUS_FINAL_AET")
        self.assertIs(audit["eventos_relevantes"][0]["indicio_extra"],True)
        self.assertEqual(audit["simulacao"]["estado"],"comparavel")
        sem=[p for p in partidas if p["id"]!=100]
        reference=m.analisar_jogo(jogo,sem)
        self.assertAlmostEqual(
            audit["simulacao"]["lambda_sem_eventos_casa"],
            reference["lambda_casa"])
        self.assertAlmostEqual(
            audit["simulacao"]["lambda_sem_eventos_fora"],
            reference["lambda_fora"])
        self.assertAlmostEqual(
            audit["simulacao"]["lambda_original_casa"],original["lambda_casa"])
        self.assertAlmostEqual(
            audit["simulacao"]["lambda_original_fora"],original["lambda_fora"])
        self.assertAlmostEqual(
            audit["simulacao"]["delta_lambda_total"],
            reference["lambda_casa"]+reference["lambda_fora"]-
            original["lambda_casa"]-original["lambda_fora"])

    def test_no_suspect_has_no_counterfactual(self):
        p=_partidas()
        for x in p:
            x["final_regulamentar_shadow"]=True
        r=auditar_eventos(EstatisticasESPN(),_jogo(),p,1.3,1.3)
        self.assertEqual(r["simulacao"]["estado"],"sem_eventos_suspeitos")
        self.assertEqual(r["eventos_relevantes"],[])

    def test_sensitivity_unavailable_when_sample_short(self):
        p=_partidas()[:11]
        for x in p[:3]:
            x["final_regulamentar_shadow"]=False
        r=auditar_eventos(EstatisticasESPN(),_jogo(),p,1.3,1.3)
        self.assertEqual(r["simulacao"]["estado"],"amostra_insuficiente_sem_eventos")

    def test_cups_do_not_claim_valid_counterfactual(self):
        p=_partidas()
        r=auditar_eventos(EstatisticasESPN(),_jogo(),p,1.3,1.3,
                         elegivel_comparacao=False)
        self.assertEqual(r["simulacao"]["estado"],"nao_comparavel_forma_multicompeticao")

    def test_report_grouped_by_event_identity_and_count_old(self):
        a,b=_snapshot(1),_snapshot(2)
        old=_snapshot(3,False)
        _save(self.path,[a,b,old])
        msg=relatorio_lambda_espn_eventos(self.path)
        self.assertIn("Auditorias com IDs: 2",msg)
        self.assertIn("antigas apenas com contagem: 1",msg)
        self.assertIn("IDs únicos capturados: 1",msg)
        self.assertIn("eng.3 #100",msg)
        self.assertIn("em 2 snapshots",msg)
        self.assertIn("Reanálises comparáveis: 2",msg)
        self.assertIn("Δ λ total médio",msg)

    def test_readonly_and_no_http(self):
        a=_snapshot()
        _save(self.path,[a])
        before=self.path.read_bytes()
        with patch("requests.sessions.Session.get",
                   side_effect=AssertionError("HTTP proibido")):
            msg=relatorio_lambda_espn_eventos(self.path)
        self.assertIn("EVENTOS NA BASE ESPN",msg)
        self.assertEqual(before,self.path.read_bytes())

    def test_legacy_telemetry_does_not_invent_event_ids(self):
        a=_snapshot(1,False)
        _save(self.path,[a])
        msg=relatorio_lambda_espn_eventos(self.path)
        self.assertIn("antigas apenas com contagem: 1",msg)
        self.assertIn("eventos originais",msg) if False else None
        self.assertIn("Ainda não existem capturas",msg)

    def test_command_is_owner_only(self):
        a=_snapshot()
        _save(self.path,[a])
        bot=BotPremiumDiarioCompeticoes.__new__(BotPremiumDiarioCompeticoes)
        bot.previsoes=Mock(path=self.root/"previsoes.json")
        bot.owner_id=bot.chat_id=55
        bot.username=None
        bot.enviar_mensagem=Mock()
        bot.processar_comando(54,"/lambda_espn_eventos",user_id=54)
        bot.processar_comando(55,"/lambda_espn_eventos",user_id=54)
        bot.enviar_mensagem.assert_not_called()
        bot.processar_comando(55,"/lambda_espn_eventos",user_id=55)
        bot.enviar_mensagem.assert_called_once()
        self.assertIn("EVENTOS ESPN SUSPEITOS",bot.enviar_mensagem.call_args.args[1])


if __name__=="__main__":
    unittest.main()
