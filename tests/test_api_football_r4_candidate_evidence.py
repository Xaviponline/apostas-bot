import tempfile
import unittest
from collections import Counter
from datetime import timedelta
from pathlib import Path
from unittest.mock import Mock,patch

from api_football_mapa_shadow import _safe_pairs
from api_football_motor_shadow import _fixture
from api_football_r4_catalogue_gaps import classify,capture as capture_g1,archive_path,report as report_g1
from api_football_r4_candidate_evidence import build,capture,report,path_for,_summary
from test_api_football_mapa_shadow import NOW,raw,op
from main_competicoes import BotPremiumDiarioCompeticoes

STAMP=NOW.replace(day=26)
DAY=(STAMP+timedelta(days=1)).date()
TARGETS={("39","1")}

class CandidateEvidenceTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path=Path(self.temp.name)/"af_mapa_shadow.sqlite3"
        self.j=_fixture(raw(1,STAMP))
        self.i=dict(op(1,STAMP),participant1Name="Home Athletic",participant2Name="Away Rovers")

    def args(self,jogos=None,items=None,audit=None):
        jogos=[self.j] if jogos is None else jogos
        items=[self.i] if items is None else items
        ids=Counter(j["event_id"] for j in jogos)
        safe,_=_safe_pairs(jogos,items,STAMP,DAY,ids)
        g1=classify(jogos,items,STAMP,DAY,ids,safe,TARGETS)
        return jogos,items,STAMP,DAY,ids,safe,g1,audit or []

    def test_candidate_features_and_controls(self):
        rows=build(*self.args())
        self.assertEqual(len(rows),1)
        x=rows[0]["candidates"][0]
        self.assertTrue(all(v>0 for v in x["similarity"]))
        self.assertEqual(x["seconds"],0)
        self.assertEqual(x["country_relation"],"equal")
        self.assertTrue(x["ids_ok"])
        self.assertEqual(x["prior"],[0,0,0])
        self.assertEqual(_summary(rows)["screen"],1)
        control=build(*self.args(items=[op(1,STAMP)]))
        self.assertEqual(control[0]["state"],"par M1")
        self.assertTrue(control[0]["candidates"][0]["m1_control"])
        conflict={"af":"other","op":"other","af_liga":39,"op_liga":"different",
                  "category":"ESPN candidata"}
        x=build(*self.args(audit=[(conflict,"conflict")]))[0]["candidates"][0]
        self.assertEqual(x["veto"],"conflito M1 liga")
        self.assertEqual(_summary(build(*self.args(audit=[(conflict,"conflict")])))["screen"],0)
        prior={"af":"old","op":"old","af_liga":39,"op_liga":"10","category":"ESPN candidata",
               "day":"2026-12-24","af_home":1,"af_away":2,"op_home":"h1","op_away":"a2"}
        x=build(*self.args(audit=[(prior,"accepted")]))[0]["candidates"][0]
        self.assertEqual(x["prior"],[1,1,1])

    def test_competing_alternatives_and_duplicate_ids(self):
        duplicate=dict(self.i)
        rows=build(*self.args(items=[self.i,duplicate]))
        self.assertEqual(rows[0]["count"],2)
        self.assertFalse(rows[0]["candidates"][0]["ids_ok"])
        self.assertEqual(_summary(rows)["screen"],0)
        competitor=raw(2,STAMP)
        competitor["league"]["id"]=40
        competitor["teams"]["home"]["id"]=99
        rows=build(*self.args(jogos=[self.j,_fixture(competitor)]))
        self.assertEqual(len(rows),1)
        self.assertEqual(rows[0]["candidates"][0]["competitors"],2)
        self.assertEqual(_summary(rows)["screen"],0)
        items=[dict(self.i,fixtureId="op-"+str(i)) for i in range(13)]
        rows=build(*self.args(items=items))
        self.assertTrue(rows[0]["truncated"])
        self.assertEqual(rows[0]["count"],13)
        self.assertEqual(len(rows[0]["candidates"]),12)

    def test_capture_isolated_and_readonly_private_report(self):
        args=self.args()
        self.assertTrue(capture(self.path,*args,STAMP))
        self.assertFalse(capture(self.path,*args,STAMP))
        self.assertFalse(capture(self.path,*args,STAMP+timedelta(days=1)))
        p=path_for(self.path);before=p.read_bytes()
        self.assertIn("Pistas: 1 | únicos 1",report(self.path))
        self.assertIn("OP op-1",report(self.path,1))
        self.assertEqual(p.read_bytes(),before)
        self.assertFalse(self.path.exists())
        b=BotPremiumDiarioCompeticoes.__new__(BotPremiumDiarioCompeticoes)
        b.owner_id=45;b.chat_id=-100123;b.username=None
        b.enviar_mensagem=Mock()
        b._h_shadow_path=Mock(return_value=self.path.with_name("h"))
        b.processar_comando(-100123,"/api_football_mapa_r4_candidatos",user_id=45)
        b.enviar_mensagem.assert_not_called()
        b.processar_comando(45,"/api_football_mapa_r4_candidatos 1",user_id=45)
        self.assertIn("G2 — candidatos",b.enviar_mensagem.call_args.args[1])
        b.processar_comando(45,"/api_football_mapa_r4_candidatos -1",user_id=45)
        self.assertIn("Formato:",b.enviar_mensagem.call_args.args[1])

    def test_g1_callback_preserved_if_g2_fails(self):
        fake={"entries":[(("39","1"),1,"sem observação M1",{})],"audit":[]}
        args=self.args()
        with patch("api_football_m1_r4_review.support",return_value=fake),patch(
            "api_football_r4_candidate_evidence.capture",side_effect=RuntimeError("test")) as sink:
            self.assertTrue(capture_g1(self.path,*args[:6],now=STAMP))
            sink.assert_called_once()
            self.assertFalse(capture_g1(self.path,*args[:6],now=STAMP))
            sink.assert_called_once()
        self.assertTrue(archive_path(self.path).is_file())
        self.assertFalse(path_for(self.path).exists())
        self.assertIn("pista dois nomes: 1/1",report_g1(self.path))
