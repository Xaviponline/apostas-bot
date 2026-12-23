import tempfile
import unittest
from contextlib import closing
from datetime import datetime,timedelta
from pathlib import Path
from unittest.mock import Mock,patch

from fonte_api_football_shadow import TZ
from api_football_recovery_auto_shadow import run,_connect
from api_football_selection_store import archive_path,enabled,metrics,summary,report
from test_api_football_same_day_shadow import fixture,STATUS

NOW=datetime(2026,12,18,9,tzinfo=TZ)
KO=NOW+timedelta(hours=3)

class SelectionStoreTests(unittest.TestCase):
    def generate(self,path,now=NOW):
        future=[fixture(i,ko=now+timedelta(hours=3)) for i in range(1,5)]
        history=[fixture(100+i,ko=now-timedelta(days=i+1),status="FT",
                         gh=2,ga=1) for i in range(45)]
        def analyse(j,hist,exclusions):
            p={1:.70,2:.68,3:.51,4:None}[j["event_id"]]
            if p is None:return None
            return {"qualidade":100,"probabilidades":{"Under 2.5 Golos":p}}
        with patch.dict("os.environ",{"API_FOOTBALL_KEY":"never_echo"}),patch(
            "api_football_same_day_shadow._pedir",side_effect=[
                (STATUS,None),({"response":future},None),({"response":history},None)
            ]) as api,patch("api_football_same_day_shadow._analise",side_effect=analyse),patch(
            "api_football_same_day_shadow.PANEL_CAP",1):
            out=run(path,True,False,now,Mock(),clock=lambda:now)
        self.assertEqual(api.call_count,3)
        return out

    def test_pregame_capture_and_reuse_result_response(self):
        with tempfile.TemporaryDirectory() as d:
            path=Path(d)/"r3.sqlite3"
            out=self.generate(path)
            self.assertIn("SA1: snapshot experimental entregue",out)
            m=metrics(archive_path(path))
            self.assertEqual(m["rounds"],1)
            self.assertEqual(sum(m["counts"].values()),4)
            self.assertEqual(m["counts"]["panel","pending"],1)
            self.assertEqual(m["counts"]["scored_not_selected","pending"],1)
            # Duplicate completed day cannot query or re-enroll.
            with patch("api_football_same_day_shadow._pedir") as api:
                run(path,True,False,NOW,Mock(),clock=lambda:NOW)
                api.assert_not_called()
            later=NOW+timedelta(days=1)
            finished=[fixture(1,ko=KO,status="FT",gh=1,ga=0),
                      fixture(2,ko=KO,status="PST"),
                      fixture(3,ko=KO,status="FT",gh=2,ga=1),
                      fixture(4,ko=KO,status="FT",gh=1,ga=0,home=99)]
            with patch.dict("os.environ",{"API_FOOTBALL_KEY":"never_echo"}),patch(
                "api_football_recovery_auto_shadow._pedir",side_effect=[
                    (STATUS,None),({"response":finished},None)]) as api:
                out=run(path,False,True,later,Mock(),clock=lambda:later)
                self.assertEqual(api.call_count,2)
            self.assertIn("Acertos 1",out)
            m=metrics(archive_path(path))
            self.assertEqual(m["scored_events"],2)
            self.assertEqual(m["scored_days"],1)
            self.assertEqual(m["counts"]["ranked_not_panel","void"],1)
            self.assertEqual(m["counts"]["not_scored","pending"],1)
            self.assertAlmostEqual(m["stats"]["panel","Under 2.5 Golos"][1],(.66-1)**2)
            self.assertAlmostEqual(m["stats"]["scored_not_selected","Under 2.5 Golos"][1],.508**2)
            self.assertIn("2/200",summary(archive_path(path)))
            archive=archive_path(path)
            before=archive.read_bytes()
            diagnostic=report(archive)
            self.assertIn("Painel: 1 | 0.116/0.090 |",diagnostic)
            self.assertIn("Rejeitados: 1 |",diagnostic)
            self.assertIn("Fora: n=0",diagnostic)
            self.assertIn("Não é comparação pareada",diagnostic)
            self.assertIn("2/200",diagnostic)
            self.assertEqual(before,archive.read_bytes())

            with closing(_connect(path)) as db:
                row=db.execute("SELECT id,state FROM predictions").fetchall()
                self.assertEqual([tuple(r) for r in row],[(1,"settled")])

    def test_before_window_no_archive_and_sink_failure_isolated(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/"old"
            self.assertFalse(enabled(NOW-timedelta(days=1)))
            self.generate(p,NOW-timedelta(days=1))
            self.assertFalse(archive_path(p).exists())
            p=Path(d)/"failed"
            with patch("api_football_selection_store.save",side_effect=RuntimeError):
                out=self.generate(p)
            self.assertIn("R3 preservado",out)
            with closing(_connect(p)) as db:
                self.assertEqual(db.execute("SELECT COUNT(*) FROM predictions").fetchone()[0],1)

    def test_private_diagnostic_and_missing_archive(self):
        from main_competicoes import BotPremiumDiarioCompeticoes
        with tempfile.TemporaryDirectory() as d:
            root=Path(d)
            self.assertIn("indisponível",report(root/"missing"))
            b=BotPremiumDiarioCompeticoes.__new__(BotPremiumDiarioCompeticoes)
            b.owner_id=45;b.chat_id=-100123;b.username=None
            b.enviar_mensagem=Mock()
            b._h_shadow_path=Mock(return_value=root/"h")
            with patch("api_football_selection_store.report",return_value="local") as run:
                b.processar_comando(-100123,"/r3_sa1",user_id=45)
                run.assert_not_called()
                b.processar_comando(45,"/r3_sa1",user_id=45)
                run.assert_called_once_with(archive_path(root/"af_r3_recovery_shadow.sqlite3"))
                b.processar_comando(45,"/r3_sa1 extra",user_id=45)
                self.assertIn("Formato:",b.enviar_mensagem.call_args.args[1])
            self.assertFalse(archive_path(root/"af_r3_recovery_shadow.sqlite3").exists())


    def test_selected_market_diagnostic(self):
        from api_football_sa1_selected import inspect,report,overlap
        from api_football_selection_store import settle
        from main_competicoes import BotPremiumDiarioCompeticoes
        from api_football_same_day_shadow import _fixture
        with tempfile.TemporaryDirectory() as d:
            root=Path(d)
            path=root/"af_r3_recovery_shadow.sqlite3"
            self.generate(path)
            archive=archive_path(path)
            later=NOW+timedelta(days=1)
            items=[fixture(1,ko=KO,status="FT",gh=1,ga=0),
                   fixture(2,ko=KO,status="FT",gh=2,ga=1),
                   fixture(3,ko=KO,status="FT",gh=1,ga=0),
                   fixture(4,ko=KO,status="FT",gh=1,ga=0)]
            fixtures={i:_fixture(item) for i,item in enumerate(items,1)}
            self.assertEqual(settle(archive,NOW.date().isoformat(),fixtures,later),4)
            before=archive.read_bytes()
            data=inspect(archive)
            m="Under 2.5 Golos"
            self.assertEqual(len(data["stats"][m,"panel"]),1)
            self.assertEqual(len(data["stats"][m,"ranked_not_panel"]),1)
            self.assertEqual(sum(map(len,data["stats"].values())),2)
            cells,support,w,bs=overlap(data,m)
            self.assertEqual((cells,support,w),(1,[1,1],1))
            self.assertAlmostEqual(bs[0],(.66-1)**2)
            self.assertAlmostEqual(bs[1],.644**2)
            msg=report(archive)
            self.assertIn("Comuns 1 | n 1/1 | peso 1",msg)
            self.assertIn("rejeitados sem escolha excluídos",msg)
            self.assertLess(len(msg),4096)
            self.assertEqual(before,archive.read_bytes())
            b=BotPremiumDiarioCompeticoes.__new__(BotPremiumDiarioCompeticoes)
            b.owner_id=45;b.chat_id=-100123;b.username=None
            b.enviar_mensagem=Mock()
            b._h_shadow_path=Mock(return_value=root/"h")
            with patch("api_football_sa1_selected.report",return_value="local") as run:
                b.processar_comando(-100123,"/r3_sa1_selecao",user_id=45)
                run.assert_not_called()
                b.processar_comando(45,"/r3_sa1_selecao",user_id=45)
                run.assert_called_once_with(archive)
                b.processar_comando(45,"/r3_sa1_selecao extra",user_id=45)
                self.assertIn("Formato:",b.enviar_mensagem.call_args.args[1])
            self.assertIn("indisponível",report(root/"missing"))
            with closing(__import__("sqlite3").connect(archive)) as db,db:
                db.execute("UPDATE events SET markets='{}' WHERE id=1")
            with self.assertRaises(ValueError):
                inspect(archive)
