import tempfile
import unittest
from collections import Counter
from datetime import timedelta
from pathlib import Path
from unittest.mock import Mock,patch

from api_football_mapa_shadow import _safe_pairs,executar_mapa,_db,_stats
from api_football_motor_shadow import _fixture
from api_football_r4_catalogue_gaps import archive_path,classify,capture,report,STATES
from test_api_football_mapa_shadow import NOW,raw,op
from main_competicoes import BotPremiumDiarioCompeticoes
from contextlib import closing

STAMP=NOW.replace(day=25)
DAY=(STAMP+timedelta(days=1)).date()
TARGETS={("39","1"),("39","999")}

class CatalogueGapTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path=Path(self.temp.name)/"af_mapa_shadow.sqlite3"
        self.j=_fixture(raw(1,STAMP))
        self.i=op(1,STAMP)

    def state(self,items,ids=None):
        ids=ids or Counter({1:1})
        pairs,_=_safe_pairs([self.j],items,STAMP,DAY,ids)
        d=classify([self.j],items,STAMP,DAY,ids,pairs,TARGETS)
        self.assertEqual((d["targets"],d["present"]),(2,1))
        self.assertTrue(d["records"][0]["target"])
        return d["records"][0]["state"]

    def test_existing_match_and_failure_classes(self):
        self.assertEqual(self.state([self.i]),STATES[0])
        self.assertEqual(self.state([dict(self.i,participant1Id=None)]),STATES[1])
        self.assertEqual(self.state([self.i],Counter({1:2})),STATES[2])
        self.assertEqual(self.state([dict(self.i,startTime=(STAMP+timedelta(hours=21)).isoformat())]),STATES[3])
        self.assertEqual(self.state([dict(self.i,tournamentCountryName="France")]),STATES[4])
        self.assertEqual(self.state([self.i,dict(self.i,fixtureId="second")]),STATES[5])
        self.assertEqual(self.state([dict(self.i,participant1Name="Home Athletic",participant2Name="Away Rovers")]),STATES[6])
        self.assertEqual(self.state([dict(self.i,participant1Name="Home Athletic",participant2Name="Different Rovers")]),STATES[7])
        self.assertEqual(self.state([]),STATES[8])

    def test_archive_round_immutable_read_only_and_private(self):
        pairs,_=_safe_pairs([self.j],[self.i],STAMP,DAY,Counter({1:1}))
        fake={"entries":[(("39","1"),2,"sem observação M1",{}),
                         (("39","999"),1,"suporte abaixo do gate",{}),
                         (("40","2"),1,"elegível",{})]}
        with patch("api_football_m1_r4_review.support",return_value=fake):
            args=(self.path,[self.j],[self.i],STAMP,DAY,Counter({1:1}),pairs)
            self.assertTrue(capture(*args,now=STAMP))
            self.assertFalse(capture(*args,now=STAMP))
            self.assertFalse(capture(*args,now=STAMP+timedelta(days=1)))
        self.assertFalse(self.path.exists())
        a=archive_path(self.path)
        before=a.read_bytes()
        msg=report(self.path)
        self.assertIn("presentes AF 1/2",msg)
        self.assertIn("par M1: 1/1 | 1",msg)
        self.assertEqual(a.read_bytes(),before)
        b=BotPremiumDiarioCompeticoes.__new__(BotPremiumDiarioCompeticoes)
        b.owner_id=45;b.chat_id=-100123;b.username=None
        b.enviar_mensagem=Mock()
        b._h_shadow_path=Mock(return_value=self.path.with_name("h"))
        b.processar_comando(-100123,"/api_football_mapa_r4_catalogo",user_id=45)
        b.enviar_mensagem.assert_not_called()
        b.processar_comando(45,"/api_football_mapa_r4_catalogo",user_id=45)
        self.assertIn("G1 — lacunas",b.enviar_mensagem.call_args.args[1])
        b.processar_comando(45,"/api_football_mapa_r4_catalogo extra",user_id=45)
        self.assertIn("Formato:",b.enviar_mensagem.call_args.args[1])

    def test_callback_failure_preserves_M1_and_provider_budget(self):
        odds=Mock(provider="oddspapi",configurada=True,contexto_operacao=None)
        odds._get_papi.return_value=[self.i]
        status={"response":{"subscription":{"active":True,"plan":"pro"},"requests":{"current":1,"limit_day":7500}}}
        with patch.dict("os.environ",{"API_FOOTBALL_KEY":"never_echo"}),patch(
            "api_football_identidade_shadow._pedir",side_effect=[(status,None),({"response":[raw(1,STAMP)]},None)]) as af,patch(
            "api_football_r4_catalogue_gaps.capture",side_effect=RuntimeError("test")) as sink:
            out=executar_mapa(self.path,odds,lambda *a:True,True,STAMP,Mock())
            self.assertIn("novas observações 1",out)
            sink.assert_called_once()
            self.assertEqual(af.call_count,2)
            odds._get_papi.assert_called_once()
        with closing(_db(self.path)) as db:
            self.assertEqual(_stats(db)["unique"],1)
        self.assertFalse(archive_path(self.path).exists())
