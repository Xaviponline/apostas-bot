import tempfile
import unittest
from contextlib import closing
from datetime import timedelta
from pathlib import Path
from unittest.mock import Mock,patch

from main_competicoes import BotPremiumDiarioCompeticoes
from monitor_operacional import MonitorOperacional
from api_football_recovery_auto_shadow import run,round_complete,daily_summary,_connect
from test_api_football_recovery_auto_shadow import NOW,successful

class PrimaryModeTests(unittest.TestCase):
    def test_primary_skips_legacy_schedule_and_old_collectors(self):
        b=BotPremiumDiarioCompeticoes.__new__(BotPremiumDiarioCompeticoes)
        b._legacy_auto=False
        b.owner_id=45;b.chat_id=45
        b.previsoes=Mock()
        b._rotinas_diarias=Mock()
        b._rotinas_diarias.enviar_relatorio_se_devido.return_value=False
        b._agenda_analise_diaria=Mock()
        b.enviar_mensagem=Mock()
        for name in ("_publicar_analises_faseadas_se_devido","_avisar_prejogo_se_devido",
                     "_avisar_resultados_owner_se_devido","_scout_auto_se_devido",
                     "_fonte_alt_auto_se_devido","_r3_recovery_se_devido","_h_auto_se_devido",
                     "_mapa_auto_se_devido","_a2_f1_auto_se_devido"):
            setattr(b,name,Mock())
        self.assertFalse(b._executar_analise_auto_se_devida())
        b._agenda_analise_diaria.executar_se_devido.assert_not_called()
        b._rotinas_diarias_se_devido()
        b._rotinas_diarias.liquidar_se_devido.assert_not_called()
        b._scout_auto_se_devido.assert_not_called()
        b._fonte_alt_auto_se_devido.assert_not_called()
        b._r3_recovery_se_devido.assert_called_once()
        b._h_auto_se_devido.assert_called_once()
        b._a2_f1_auto_se_devido.assert_called_once()

    def test_r3_can_start_without_reading_legacy_markers(self):
        with tempfile.TemporaryDirectory() as d:
            b=BotPremiumDiarioCompeticoes.__new__(BotPremiumDiarioCompeticoes)
            b._legacy_auto=False
            b.owner_id=45;b.chat_id=45
            b.previsoes=Mock();b.previsoes.dados={"previsoes":[]}
            b._h_shadow_path=Mock(return_value=Path(d)/"h.sqlite3")
            b._af_shadow_ocupado=Mock(return_value=False)
            b._iniciar_af_shadow=Mock()
            b._agenda_analise_diaria=Mock()
            b._agenda_analise_diaria._ler_tentativas.side_effect=RuntimeError("legacy unavailable")
            with patch("main_competicoes.datetime") as dt:
                dt.now.return_value=NOW
                b._r3_recovery_se_devido()
                b._iniciar_af_shadow.assert_called_once()
                b._agenda_analise_diaria._ler_tentativas.assert_not_called()
                b._agenda_analise_diaria._ler_estado.assert_not_called()
                b._iniciar_af_shadow.reset_mock();b._r3_next_check=0
                b.previsoes.dados={"previsoes":[{"data_jogo":NOW.date().isoformat(),"modelo_versao":"V1.2"}]}
                b._r3_recovery_se_devido()
                b._iniciar_af_shadow.assert_not_called()

    def test_monitor_uses_actual_r3_and_separate_results(self):
        with tempfile.TemporaryDirectory() as d:
            path=Path(d)/"r3.sqlite3"
            m=MonitorOperacional(Path(d)/"monitor.json")
            agenda=Mock();backups=Mock();backups._nomes.return_value=[]
            self.assertFalse(round_complete(path,NOW))
            with patch("api_football_recovery_auto_shadow.report",side_effect=successful):
                run(path,True,False,NOW,Mock(),clock=lambda:NOW)
            self.assertTrue(round_complete(path,NOW))
            self.assertFalse(round_complete(path,NOW+timedelta(days=1)))
            report=m.relatorio(agenda,backups,NOW,r3_primary=True,r3_path=path)
            self.assertIn("Ronda R3 de hoje: ✅",report)
            agenda.relatorio.assert_not_called()
            with closing(_connect(path,True)) as db:
                with db:db.execute("UPDATE predictions SET state='settled',gh=1,ga=0")
            self.assertIn("✅ 1 | ❌ 0",daily_summary(path,NOW+timedelta(days=1)))
