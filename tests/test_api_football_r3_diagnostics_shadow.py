import json
import tempfile
import unittest
from contextlib import closing
from datetime import datetime,timedelta
from pathlib import Path
from unittest.mock import Mock,patch

from fonte_api_football_shadow import TZ
from api_football_recovery_auto_shadow import _connect,run
from api_football_r3_comparison_shadow import report
from api_football_same_day_shadow import report as daily
from main_competicoes import BotPremiumDiarioCompeticoes
from test_api_football_same_day_shadow import fixture,NOW,STATUS

TODAY=datetime(2026,12,10,11,tzinfo=TZ)
MARKET="Under 3.5 Golos"

class DiagnosticsTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name)
        self.path=self.root/"af_r3_recovery_shadow.sqlite3"
        self.capture=TODAY-timedelta(days=1)
        with closing(_connect(self.path,True)) as db,db:
            for i,gh,ga,p,w,shift in (
                (1,1,1,.6,.8,0),(2,3,2,.7,.5,0),(3,1,0,.7,.7,1)):
                db.execute("""INSERT INTO predictions(id,day,liga,season,home,away,ko,captured,name,league,market,prob,rank,state,gh,ga)
                    VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                    (i,self.capture.date().isoformat(),39,2026,1,2,(self.capture+timedelta(hours=3)).timestamp(),
                    self.capture.timestamp(),"A vs B","League",MARKET,p,i,"settled",gh,ga))
                db.execute("INSERT INTO weighted_w1 VALUES(?,?,?,?,?,?,?,?,?,?)",
                    (i,"W1",self.capture.timestamp()+shift,json.dumps({MARKET:w}),1.6,1.1,100,60.,8.,8.))

    def test_exact_paired_metrics_and_no_write(self):
        before=self.path.read_bytes()
        s=report(self.path,TODAY)
        self.assertIn("liquidadas 3 | pares válidos 2 | liquidadas sem par válido 1",s)
        self.assertIn("Brier: 0.325 / 0.145 / 0.225",s)
        self.assertIn("Ontem 2026-12-09: 2 pares",s)
        self.assertIn("não gate CW1",s)
        self.assertEqual(self.path.read_bytes(),before)
        with closing(_connect(self.path,True)) as db,db:
            db.execute("UPDATE weighted_w1 SET probs=? WHERE id=1",
                       ('{"Under 3.5 Golos":0.8,"Under 3.5 Golos":0.7}',))
        self.assertIn("pares válidos 1",report(self.path,TODAY))

    def test_daily_settlement_adds_comparison(self):
        with patch("api_football_recovery_auto_shadow._settle",
                   return_value="📊 R3 — RESULTADOS EXPERIMENTAIS\nAcertos 1"):
            out=run(self.path,False,True,TODAY,Mock(),clock=lambda:TODAY)
        self.assertIn("Acertos 1",out)
        self.assertIn("COMPARAÇÃO PAREADA",out)

    def test_private_status(self):
        b=BotPremiumDiarioCompeticoes.__new__(BotPremiumDiarioCompeticoes)
        b.owner_id=45;b.chat_id=-100123;b.username=None
        b.enviar_mensagem=Mock()
        b._h_shadow_path=Mock(return_value=self.root/"h")
        b.processar_comando(-100123,"/r3_comparacao",user_id=45)
        b.enviar_mensagem.assert_called_once()
        self.assertIn("painel pessoal é privado",b.enviar_mensagem.call_args.args[1])
        b.enviar_mensagem.reset_mock()
        b.processar_comando(45,"/r3_comparacao",user_id=45)
        self.assertIn("COMPARAÇÃO PAREADA",b.enviar_mensagem.call_args.args[1])

    def test_universe_audit_does_not_add_requests_or_candidates(self):
        a=fixture(1,lid=999)
        a["league"].update(name="Regional Premier League",country="Testland")
        b=fixture(2,lid=998)
        b["league"].update(name="U19 League",country="Testland")
        c=fixture(3,lid=997)
        c["league"].update(name="Women's League",country="Testland")
        capture=Mock(return_value=0)
        with patch.dict("os.environ",{"API_FOOTBALL_KEY":"never_echo"}),patch(
            "api_football_same_day_shadow._pedir",side_effect=[
                (STATUS,None),({"response":[a,b,c]},None)]) as api:
            out=daily(NOW,Mock(),clock=lambda:NOW,capture=capture)
        self.assertIn("Fora do universo/candidatos E1: 3 jogos",out)
        self.assertIn("Candidata a auditoria (não aprovada): AF 999/",out)
        self.assertNotIn("Candidata a auditoria (não aprovada): AF 998/",out)
        self.assertNotIn("Candidata a auditoria (não aprovada): AF 997/",out)
        self.assertIn("capacidade de painel 0/12",out)
        self.assertEqual(api.call_count,2)
        self.assertEqual(capture.call_args.args[1],[])
