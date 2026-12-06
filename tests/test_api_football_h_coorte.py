import tempfile
import unittest
from contextlib import closing
from datetime import datetime,timedelta
from pathlib import Path
from unittest.mock import Mock,patch
from zoneinfo import ZoneInfo
from api_football_h_shadow import _h,_calibrar,parametros,prever
from api_football_h_coorte import (_connect,_ativar,_guardar,_liquidar,_counts,
    executar_h,relatorio_h,devido_h,MODELS)
from api_football_motor_shadow import _fixture
from main_competicoes import BotPremiumDiarioCompeticoes

TZ=ZoneInfo("Europe/Lisbon")
NOW=datetime(2026,12,4,21,tzinfo=TZ)
KO=NOW+timedelta(hours=19)
DAY=KO.date()
P=(.45,.65,.5,.75,.4,.25,.35)
PROBS={k:P for k in MODELS}

def raw(i=123,ko=KO,status="NS",gh=None,ga=None,home=1,away=2):
    return {"fixture":{"id":i,"date":ko.isoformat(),"status":{"short":status}},
            "league":{"id":39,"season":2026,"name":"Premier League","country":"England"},
            "teams":{"home":{"id":home,"name":"Home"},"away":{"id":away,"name":"Away"}},
            "score":{"fulltime":{"home":gh,"away":ga}}}

class HModelTests(unittest.TestCase):
    def test_combine_and_calibrate(self):
        a=(.3,.4,.4,.7,.5,.2,.3)
        b=(.5,.7,.5,.8,.4,.3,.3)
        f=(.4,.6,.4,.7,.6,.2,.2)
        h=_h(a,b,f,.75)
        self.assertEqual(h[0],.5)
        self.assertGreaterEqual(h[1],h[0])
        self.assertEqual(h[4:],f[4:])
        hc=_calibrar(h,(1.25,1.5))
        self.assertAlmostEqual(sum(hc[4:]),1)
        self.assertLessEqual(hc[0],hc[1])
        self.assertTrue(all(0<x<1 for x in hc))

    def test_prediction_excludes_capture_day_and_future(self):
        j=_fixture(raw())
        history=[_fixture(raw(i=i+10,ko=NOW-timedelta(days=i))) for i in range(-1,4)]
        with patch("api_football_h_shadow._pred_base",return_value=(P,P,P)) as pred:
            p=prever(j,history,{"w":.5,"temps":[1,1]},NOW.date())
        self.assertEqual(set(p),set(MODELS))
        self.assertEqual(len(pred.call_args.args[1]),3)
        self.assertTrue(all(x["timestamp"]<NOW.timestamp() for x in pred.call_args.args[1]))
        self.assertEqual(parametros(history,NOW.date())["n_cal"],0)

class CohortTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path=Path(self.temp.name)/"af_h_shadow.sqlite3"

    def test_no_creation_on_status_and_no_implicit_auto(self):
        self.assertIn("não ativada",relatorio_h(self.path,NOW))
        self.assertFalse(devido_h(self.path,NOW))
        self.assertFalse(self.path.exists())

    def test_immutable_prediction_and_ft_only(self):
        j=_fixture(raw())
        with closing(_connect(self.path,True)) as db:
            _ativar(db,NOW)
            self.assertTrue(_guardar(db,j,PROBS,NOW,DAY))
            self.assertFalse(_guardar(db,j,{k:(.2,)*7 for k in MODELS},NOW,DAY))
            self.assertFalse(_guardar(db,_fixture(raw(i=2)),PROBS,KO-timedelta(minutes=1),DAY))
            self.assertEqual(_liquidar(db,[raw(status="FT",gh=2,ga=1)],KO+timedelta(hours=2),DAY.isoformat()),0)
            self.assertEqual(_liquidar(db,[raw(status="FT",gh=2,ga=1,home=5)],KO+timedelta(hours=4),DAY.isoformat()),0)
            self.assertEqual(_liquidar(db,[raw(status="FT",gh=2,ga=1)],KO+timedelta(hours=4),DAY.isoformat()),1)
            self.assertEqual(_liquidar(db,[raw(status="FT",gh=4,ga=1)],KO+timedelta(hours=5),DAY.isoformat()),0)
            r=db.execute("SELECT gh,ga,probs FROM predictions").fetchone()
            self.assertEqual((r["gh"],r["ga"]),(2,1))
            self.assertEqual(_counts(db)[0]["settled"],1)
        self.assertIn("Brier / LogLoss",relatorio_h(self.path,KO+timedelta(days=1)))

    def test_changed_schedule_void(self):
        with closing(_connect(self.path,True)) as db:
            _ativar(db,NOW)
            self.assertTrue(_guardar(db,_fixture(raw()),PROBS,NOW,DAY))
            self.assertEqual(_liquidar(db,[raw(ko=KO+timedelta(hours=2))],KO+timedelta(hours=3),DAY.isoformat()),0)
            self.assertEqual(_counts(db)[0]["void"],1)

    def test_activation_capture_and_durable_claim(self):
        status={"response":{"subscription":{"active":True,"plan":"pro"},"requests":{"current":1,"limit_day":7500}}}
        with patch.dict("os.environ",{"API_FOOTBALL_KEY":"never_echo"}),patch(
            "api_football_h_coorte._pedir",side_effect=[(status,None),({"response":[raw()]},None),
                ({"response":[]},None)]) as call,patch("api_football_h_coorte.prever",return_value=PROBS):
            out=executar_h(self.path,True,NOW,Mock(),clock=lambda:NOW)
            self.assertIn("novos registos: 1",out)
            self.assertEqual(call.call_count,3)
            out=executar_h(self.path,True,NOW,Mock(),clock=lambda:NOW)
            self.assertIn("já tentada",out)
            self.assertEqual(call.call_count,3)
        self.assertFalse(devido_h(self.path,NOW))
        self.assertTrue(devido_h(self.path,NOW+timedelta(days=1)))
        self.assertNotIn("never_echo",out)

    def test_real_model_end_to_end_and_settlement(self):
        # Exercise the actual archive fit, calibration, capture and FT
        # settlement without mocking the mathematical model.
        history=[raw(i=1000+i,ko=NOW-timedelta(days=60-i),
                     status="FT",gh=i%4,ga=(i+1)%3,
                     home=1 if i%2 else 2,away=2 if i%2 else 1)
                 for i in range(60)]
        status={"response":{"subscription":{"active":True,"plan":"pro"},
                            "requests":{"current":1,"limit_day":7500}}}
        with patch.dict("os.environ",{"API_FOOTBALL_KEY":"never_echo"}),patch(
            "api_football_h_coorte._pedir",side_effect=[
                (status,None),({"response":[raw()]},None),
                ({"response":history},None),
                (status,None),({"response":[raw(status="FT",gh=2,ga=1)]},None),
                ({"response":[]},None)]) as call:
            out=executar_h(self.path,True,NOW,Mock(),clock=lambda:NOW)
            self.assertIn("novos registos: 1",out)
            later=NOW+timedelta(days=2)
            out=executar_h(self.path,False,later,Mock(),clock=lambda:later)
            self.assertIn("novas liquidações: 1",out)
            self.assertIn("Brier / LogLoss",out)
            self.assertEqual(call.call_count,6)
        with closing(_connect(self.path)) as db:
            self.assertEqual(_counts(db)[0]["settled"],1)

    def test_manual_retry_partial_is_bounded_and_preserves_rows(self):
        status={"response":{"subscription":{"active":True,"plan":"pro"},
                            "requests":{"current":1,"limit_day":7500}}}
        with patch.dict("os.environ",{"API_FOOTBALL_KEY":"never_echo"}),patch(
            "api_football_h_coorte._pedir",side_effect=[
                (status,None),(None,"falha na ligação/resposta"),
                (status,None),({"response":[raw()]},None),({"response":[]},None)
            ]) as call,patch("api_football_h_coorte.prever",return_value=PROBS):
            out=executar_h(self.path,True,NOW,Mock(),clock=lambda:NOW)
            self.assertIn("calendário falha",out)
            out=executar_h(self.path,True,NOW,Mock(),clock=lambda:NOW)
            self.assertIn("novos registos: 1",out)
            out=executar_h(self.path,True,NOW,Mock(),clock=lambda:NOW)
            self.assertIn("já tentada",out)
            self.assertEqual(call.call_count,5)

    def test_runtime_error_returns_safe_reason(self):
        with patch("api_football_h_coorte._pedir",side_effect=RuntimeError("secret-value")),patch.dict(
            "os.environ",{"API_FOOTBALL_KEY":"never_echo"}):
            out=executar_h(self.path,True,NOW,Mock(),clock=lambda:NOW)
        self.assertIn("RuntimeError",out)
        self.assertNotIn("secret-value",out)
        self.assertTrue(self.path.exists())

    def test_quota_fail_closed(self):
        status={"response":{"subscription":{"active":True,"plan":"pro"},"requests":{"current":7499,"limit_day":7500}}}
        with patch.dict("os.environ",{"API_FOOTBALL_KEY":"never_echo"}),patch(
            "api_football_h_coorte._pedir",return_value=(status,None)) as call:
            out=executar_h(self.path,True,NOW,Mock(),clock=lambda:NOW)
        self.assertIn("plano/quota insuficiente",out)
        self.assertEqual(call.call_count,1)

    def test_quality_exclusions_complete_without_retry(self):
        status={"response":{"subscription":{"active":True,"plan":"pro"},"requests":{"current":1,"limit_day":7500}}}
        with patch.dict("os.environ",{"API_FOOTBALL_KEY":"never_echo"}),patch(
            "api_football_h_coorte._pedir",side_effect=[
                (status,None),({"response":[raw(),raw(i=124)]},None),({"response":[]},None)
            ]) as call,patch("api_football_h_coorte.prever",side_effect=[PROBS,None]):
            out=executar_h(self.path,True,NOW,Mock(),clock=lambda:NOW)
            self.assertIn("novos registos: 1",out)
            self.assertIn("Exclusões por qualidade: amostra insuficiente: 1",out)
            self.assertIn("rondas completas 1 (com exclusões 1) | incompletas 0",out)
            with closing(_connect(self.path)) as db:
                self.assertEqual(db.execute("SELECT state FROM runs").fetchone()[0],"complete_exclusions")
                self.assertEqual(_counts(db)[1],1)
            self.assertIn("já tentada",executar_h(self.path,True,NOW,Mock(),clock=lambda:NOW))
            self.assertEqual(call.call_count,3)

    def test_technical_error_overrides_quality_exclusions(self):
        status={"response":{"subscription":{"active":True,"plan":"pro"},"requests":{"current":1,"limit_day":7500}}}
        with patch.dict("os.environ",{"API_FOOTBALL_KEY":"never_echo"}),patch(
            "api_football_h_coorte._pedir",side_effect=[
                (status,None),({"response":[raw(),raw(i=124)]},None),({"response":[]},None)
            ]),patch("api_football_h_coorte.prever",side_effect=[None,ValueError("test")]):
            out=executar_h(self.path,True,NOW,Mock(),clock=lambda:NOW)
            self.assertIn("Exclusões por qualidade",out)
            self.assertIn("Falhas técnicas/proteções: previsão ValueError",out)
            with closing(_connect(self.path)) as db:
                self.assertEqual(db.execute("SELECT state FROM runs").fetchone()[0],"partial")
                self.assertEqual(_counts(db)[1],0)

    def test_owner_only_commands(self):
        b=BotPremiumDiarioCompeticoes.__new__(BotPremiumDiarioCompeticoes)
        b.username=None
        b.enviar_mensagem=Mock()
        b._e_owner_admin=Mock(side_effect=lambda cid,uid: cid==45 and uid==45)
        b._h_shadow_path=Mock(return_value=self.path)
        b._iniciar_af_shadow=Mock()
        b.processar_comando(45,"/api_football_h_iniciar",user_id=44)
        b._iniciar_af_shadow.assert_not_called()
        b.processar_comando(45,"/api_football_h_iniciar",user_id=45)
        b._iniciar_af_shadow.assert_called_once()
        b.processar_comando(45,"/api_football_h_status",user_id=45)
        self.assertIn("não ativada",b.enviar_mensagem.call_args.args[1])
