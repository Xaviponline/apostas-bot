import tempfile
import unittest
from contextlib import closing
from datetime import datetime,timedelta
from pathlib import Path
from unittest.mock import Mock,patch

from fonte_api_football_shadow import TZ
from api_football_motor_shadow import _fixture
from api_football_recovery_auto_shadow import due,run,deliver,status,_connect
from main_competicoes import BotPremiumDiarioCompeticoes

NOW=datetime(2026,12,7,9,5,tzinfo=TZ)
KO=NOW+timedelta(hours=2)
STATUS={"response":{"subscription":{"active":True,"plan":"pro"},"requests":{"current":1,"limit_day":7500}}}

def fixture(i=1,status="NS",gh=None,ga=None,home=1,away=2,ko=KO):
    return {"fixture":{"id":i,"date":ko.isoformat(),"status":{"short":status}},
            "league":{"id":39,"season":2026,"name":"Premier League","country":"England"},
            "teams":{"home":{"id":home,"name":"Home FC"},"away":{"id":away,"name":"Away FC"}},
            "score":{"fulltime":{"home":gh,"away":ga}}}

def successful(now,sessao,clock,capture):
    j=_fixture(fixture())
    n=capture(now.date(),[({"mercado":"Under 2.5 Golos","probabilidade":.65},j)],now)
    return f"saved {n}"

class RecoveryAutoTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path=Path(self.temp.name)/"r3.sqlite3"

    def test_freeze_send_once_and_no_replay_after_success(self):
        self.assertEqual(due(self.path,NOW,False),(False,False))
        self.assertFalse(self.path.exists())
        self.assertEqual(due(self.path,NOW,True),(True,False))
        with patch("api_football_recovery_auto_shadow.report",side_effect=successful) as r:
            self.assertIn("saved 1",run(self.path,True,False,NOW,Mock(),clock=lambda:NOW))
            self.assertEqual(due(self.path,NOW+timedelta(hours=1),True),(False,False))
            run(self.path,True,False,NOW+timedelta(hours=1),Mock(),clock=lambda:NOW)
            self.assertEqual(r.call_count,1)
        send=Mock()
        self.assertFalse(deliver(self.path,NOW-timedelta(hours=1),send))
        self.assertTrue(deliver(self.path,NOW,send))
        self.assertIn("Sem odd Betano validada",send.call_args.args[0])
        self.assertFalse(deliver(self.path,NOW,send))
        self.assertIn("1/12 congeladas | 1 enviadas",status(self.path,NOW))

    def test_failed_attempt_is_bounded_and_no_late_capture(self):
        with patch("api_football_recovery_auto_shadow.report",return_value="technical failure") as r:
            run(self.path,True,False,NOW,Mock(),clock=lambda:NOW)
            self.assertEqual(due(self.path,NOW,True),(False,False))
            self.assertEqual(due(self.path,NOW+timedelta(hours=1),True),(True,False))
            self.assertEqual(r.call_count,1)
        later=NOW+timedelta(hours=1)
        with patch("api_football_recovery_auto_shadow.report",side_effect=successful):
            self.assertIn("saved 0",run(self.path,True,False,later,Mock(),clock=lambda:KO))
        self.assertIn("0/12 congeladas",status(self.path,NOW))

    def test_final_only_and_strict_identity(self):
        with patch("api_football_recovery_auto_shadow.report",side_effect=successful):
            run(self.path,True,False,NOW,Mock(),clock=lambda:NOW)
        later=NOW+timedelta(days=1)
        self.assertEqual(due(self.path,later,False),(False,True))
        with patch.dict("os.environ",{"API_FOOTBALL_KEY":"never_echo"}),patch(
            "api_football_recovery_auto_shadow._pedir",side_effect=[
                (STATUS,None),({"response":[fixture(status="FT",gh=2,ga=0,home=5)]},None)
            ]):
            run(self.path,False,True,later,Mock(),clock=lambda:later)
        self.assertIn("pendentes 1",status(self.path,later))
        later+=timedelta(days=1)
        with patch.dict("os.environ",{"API_FOOTBALL_KEY":"never_echo"}),patch(
            "api_football_recovery_auto_shadow._pedir",side_effect=[
                (STATUS,None),({"response":[fixture(status="FT",gh=1,ga=0)]},None)
            ]):
            self.assertIn("Acertos 1",run(self.path,False,True,later,Mock(),clock=lambda:later))
        self.assertIn("liquidadas 1 | acertos 1",status(self.path,later))
        with closing(_connect(self.path)) as db:
            row=db.execute("SELECT state,gh,ga,prob FROM predictions").fetchone()
            self.assertEqual(tuple(row),("settled",1,0,.65))

    def test_owner_status_and_fallback_suppressed_when_official_exists(self):
        b=BotPremiumDiarioCompeticoes.__new__(BotPremiumDiarioCompeticoes)
        b.username=None;b.owner_id=45;b.chat_id=45
        b.enviar_mensagem=Mock()
        b._e_owner_admin=Mock(side_effect=lambda cid,uid: cid==45 and uid==45)
        b._h_shadow_path=Mock(return_value=self.path)
        b._iniciar_af_shadow=Mock()
        b._af_shadow_ocupado=Mock(return_value=False)
        b._agenda_analise_diaria=Mock()
        b._agenda_analise_diaria._ler_tentativas.return_value=["09:00"]
        b._agenda_analise_diaria._ler_estado.return_value={}
        b.previsoes=Mock()
        b.previsoes.dados={"previsoes":[]}
        b.processar_comando(45,"/api_football_recuperacao_auto_status",user_id=44)
        b.enviar_mensagem.assert_not_called()
        b.processar_comando(45,"/api_football_recuperacao_auto_status",user_id=45)
        self.assertIn("Ainda sem rondas",b.enviar_mensagem.call_args.args[1])
        with patch("main_competicoes.datetime") as dt:
            dt.now.return_value=NOW
            b._r3_recovery_se_devido()
            b._iniciar_af_shadow.assert_called_once()
            b._iniciar_af_shadow.reset_mock();b._r3_next_check=0
            b.previsoes.dados={"previsoes":[{"data_jogo":NOW.date().isoformat(),"modelo_versao":"V1.2"}]}
            b._r3_recovery_se_devido()
            b._iniciar_af_shadow.assert_not_called()
