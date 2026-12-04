import unittest
from threading import Event
from unittest.mock import Mock
from af_shadow_job import AFShadowJob
from main_competicoes import BotPremiumDiarioCompeticoes


class AFShadowJobTests(unittest.TestCase):
    def setUp(self):
        self.job=AFShadowJob()
        self.addCleanup(self.job.fechar)

    def test_ack_duplicate_and_delivery(self):
        gate=Event()
        self.addCleanup(gate.set)
        enviar=Mock()
        def work():
            gate.wait(2)
            return "resultado"
        self.assertTrue(self.job.iniciar(45,"Backtest",work,enviar))
        self.assertIn("recebido",enviar.call_args.args[1])
        self.assertTrue(self.job.ocupado)
        self.assertFalse(self.job.entregar(enviar))
        other=Mock()
        self.assertFalse(self.job.iniciar(45,"Motor",other,enviar))
        self.assertIn("Não foi iniciada",enviar.call_args.args[1])
        gate.set()
        self.job._future.result(timeout=3)
        self.assertTrue(self.job.entregar(enviar))
        self.assertIn("resultado",enviar.call_args.args[1])
        self.assertFalse(self.job.ocupado)
        other.assert_not_called()

    def test_retry_telegram_and_redacted_exception(self):
        enviar=Mock()
        def work():
            raise ValueError("private-secret")
        self.job.iniciar(45,"Backtest",work,enviar)
        with self.assertRaises(ValueError):
            self.job._future.result(timeout=3)
        enviar.side_effect=RuntimeError("Telegram unavailable")
        with self.assertRaises(RuntimeError):
            self.job.entregar(enviar)
        self.assertTrue(self.job.ocupado)
        enviar.side_effect=None
        self.assertTrue(self.job.entregar(enviar))
        self.assertNotIn("private-secret",enviar.call_args.args[1])
        self.assertFalse(self.job.ocupado)

    def test_busy_catalogue_does_not_consume_quota(self):
        b=BotPremiumDiarioCompeticoes.__new__(BotPremiumDiarioCompeticoes)
        b.username=None
        b._e_owner_admin=Mock(return_value=True)
        b._af_shadow_job=self.job
        b.enviar_mensagem=Mock()
        b.odds=Mock()
        b._quota_permite_captura=Mock()
        self.job.iniciar(45,"Backtest",lambda:"resultado",b.enviar_mensagem)
        b.processar_comando(45,"/api_football_lacunas_shadow",user_id=45)
        b._quota_permite_captura.assert_not_called()
        self.assertIn("em curso",b.enviar_mensagem.call_args.args[1])
