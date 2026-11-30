"""Passive ESPN/opponent audit tests: no extra APIs, no forecast changes."""
import json
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import Mock, patch

from estatisticas_espn import EstatisticasESPN
from lambda_dados_qualidade_shadow import (
    _ppg_adversario, _rivais_utilizados, telemetria_analise,
)
from lambda_auditoria_dados_shadow import relatorio_lambda_dados
from lambda_prospectivo_shadow import criar_registo
from main_competicoes import BotPremiumDiarioCompeticoes


def p(id_,h,a,gc,gf,comprovado=True):
    return {"id":id_,"casa_id":h,"fora_id":a,"golos_casa":gc,
            "golos_fora":gf,"timestamp":1795000000-id_,
            "final_regulamentar_shadow":comprovado}


def _snapshot(i=1, com_dados=True):
    kickoff=datetime(2026,12,5,18,tzinfo=timezone.utc)
    jogo={"id":990000+i,"timestamp":kickoff.timestamp(),
          "casa_id":1,"fora_id":2,"casa":"Casa","fora":"Fora",
          "liga_codigo":"eng.1"}
    liga=[
        p(1,1,100,2,1),p(2,2,200,0,2),
        p(3,100,3,3,1),p(4,4,100,1,2),p(5,100,5,1,1),
        p(6,200,6,3,1),p(7,7,200,2,0),p(8,200,8,2,0),
        p(9,1,201,1,1,False),p(10,9,10,1,1),
    ]
    analise={
        "jogo":jogo,"liga_codigo":"eng.1",
        "lambda_casa":1.4,"lambda_fora":1.3,
        "media_liga_casa":1.6,"media_liga_fora":1.2,
        "probabilidades":EstatisticasESPN._probabilidades(1.4,1.3),
        "qualidade":93,"amostra_casa":6,"amostra_fora":6,
        "amostra_casa_local":3,"amostra_fora_local":2,
        "amostra_liga":len(liga),"ppg_casa":1.4,"ppg_fora":1.2,
    }
    if com_dados:
        analise["auditoria_dados"]=telemetria_analise(
            1,2,liga,liga,liga,False,False)
    with patch("lambda_prospectivo_shadow.datetime",wraps=datetime) as clk:
        clk.now.return_value=datetime(2026,11,30,15,tzinfo=timezone.utc)
        s=criar_registo(analise)
    final={"versao":1,"chave":s["chave"],"jogo":s["jogo"],
           "liga_codigo":"eng.1","golos_casa":2,"golos_fora":2,
           "fonte":"ESPN_STATUS_FINAL"}
    return s,final


def save(path,rows):
    path.write_text(
        "".join(json.dumps(x,ensure_ascii=False)+"\n" for x in rows),
        encoding="utf-8"
    )


class ESPNQualityAuditTests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name)
        self.path=self.root/"lambda_prospectivo_shadow.jsonl"
        self.res=self.root/"lambda_prospectivo_resultados.jsonl"

    def test_ppg_opponent_excludes_target_team_and_requires_3(self):
        liga=[
            p(1,1,100,9,0),  # Match vs target must not influence PPG
            p(2,100,3,2,0),p(3,100,4,2,2),p(4,5,100,0,3),
        ]
        self.assertAlmostEqual(_ppg_adversario(liga,100,1),7/3)
        self.assertIsNone(_ppg_adversario(liga[:3],100,1))
        self.assertIsNone(_ppg_adversario(liga,True,1))

    def test_latest_opponents_respect_venue_and_limit(self):
        liga=[p(1,1,100,2,0),p(2,102,1,0,2),p(3,1,103,2,0)]
        self.assertEqual(_rivais_utilizados(liga,1,True,"casa"),[100,103])
        self.assertEqual(_rivais_utilizados(liga,1,False,"casa"),[100,102,103])
        self.assertEqual(_rivais_utilizados(liga,2,False,"fora"),[])

    def test_quality_counts_unverified_and_duplicate_ids(self):
        liga=[p(1,1,100,2,1),p(2,2,200,0,2,False),
              p(1,1,100,2,1)]
        liga.append({k:v for k,v in p(4,4,5,1,1).items()
                    if k!="final_regulamentar_shadow"})
        obs=telemetria_analise(1,2,liga,liga,liga)
        self.assertEqual(obs["historico_liga_jogos"],4)
        self.assertEqual(obs["regulamentar_comprovado"],2)
        self.assertEqual(obs["regulamentar_nao_comprovado"],1)
        self.assertEqual(obs["estado_sem_flag"],1)
        self.assertEqual(obs["ids_duplicados"],1)

    def test_aet_not_proven_regulation_and_training_not_silently_modified(self):
        evento={
            "id":"4321","date":"2026-11-25T18:00Z",
            "status":{"type":{"name":"STATUS_FINAL_AET",
                              "description":"After Extra Time",
                              "state":"post","completed":True}},
            "competitions":[{"competitors":[
                {"homeAway":"home","score":"2","team":{"id":"101"}},
                {"homeAway":"away","score":"1","team":{"id":"202"}},
            ]}],
        }
        normal=EstatisticasESPN._normalizar_resultado(evento,"uefa.champions")
        self.assertIsNotNone(normal)
        self.assertIs(normal["final_regulamentar_shadow"],False)
        self.assertEqual(normal["golos_casa"],2)  # Only flag; official motor unchanged

    def test_snapshot_telemetry_frozen_without_changing_lambdas(self):
        snap,_=_snapshot()
        self.assertAlmostEqual(snap["lambda_casa"],1.4)
        self.assertAlmostEqual(snap["lambda_fora"],1.3)
        self.assertEqual(snap["auditoria_dados_v1"]["qualidade"],93)
        self.assertEqual(snap["auditoria_dados_v1"]["espn"]["versao"],1)
        self.assertNotIn("comparador_regressao_golos_v1",snap)
        self.assertIn("comparador_golos_v1",snap)
        old,_=_snapshot(2,com_dados=False)
        self.assertNotIn("auditoria_dados_v1",old)

    def test_report_handles_legacy_history_without_false_claim(self):
        snap,_=_snapshot(com_dados=False)
        save(self.path,[snap])
        msg=relatorio_lambda_dados(self.path)
        self.assertIn("com auditoria nova: 0",msg)
        self.assertIn("sem auditoria antiga: 1",msg)
        self.assertIn("Ainda sem capturas novas",msg)

    def test_report_read_only_no_api_and_result_identity(self):
        a,f=_snapshot()
        legacy,_=_snapshot(2,com_dados=False)
        save(self.path,[a,legacy])
        save(self.res,[f])
        before=(self.path.read_bytes(),self.res.read_bytes())
        with patch("requests.sessions.Session.get",
                   side_effect=AssertionError("HTTP proibido")):
            msg=relatorio_lambda_dados(self.path)
        self.assertIn("com auditoria nova: 1",msg)
        self.assertIn("sem auditoria antiga: 1",msg)
        self.assertIn("eventos sem final regulamentar comprovado: 1/1",msg)
        self.assertIn("Local casa ou fora com menos de 3 jogos: 1/1",msg)
        self.assertIn("Qualidade da análise: média 93.0/100",msg)
        self.assertIn("PPG médio dos adversários",msg)
        self.assertEqual(before,(self.path.read_bytes(),self.res.read_bytes()))

    def test_report_excludes_duplicate_and_after_kickoff(self):
        a,f=_snapshot()
        late=dict(a,capturado_em_utc="2026-12-06T15:00:00+00:00")
        save(self.path,[a,a,late])
        save(self.res,[f])
        msg=relatorio_lambda_dados(self.path)
        self.assertIn("com auditoria nova: 1",msg)
        self.assertIn("duplicado=2",msg)

    def test_owner_only_command(self):
        a,f=_snapshot()
        save(self.path,[a]);save(self.res,[f])
        bot=BotPremiumDiarioCompeticoes.__new__(BotPremiumDiarioCompeticoes)
        bot.previsoes=Mock(path=self.root/"previsoes.json")
        bot.owner_id=bot.chat_id=55
        bot.username=None
        bot.enviar_mensagem=Mock()
        bot.processar_comando(54,"/lambda_dados",user_id=54)
        bot.processar_comando(55,"/lambda_dados",user_id=54)
        bot.enviar_mensagem.assert_not_called()
        bot.processar_comando(55,"/lambda_dados",user_id=55)
        bot.enviar_mensagem.assert_called_once()
        self.assertIn("AUDITORIA DE DADOS ESPN",bot.enviar_mensagem.call_args.args[1])


if __name__=="__main__":
    unittest.main()
