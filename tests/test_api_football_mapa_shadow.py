import tempfile
import unittest
from collections import Counter
from contextlib import closing
from datetime import datetime,timedelta
from pathlib import Path
from unittest.mock import Mock,patch
from zoneinfo import ZoneInfo
from api_football_mapa_shadow import (
    _db,_stats,_safe_pairs,executar_mapa,relatorio_mapa,devido_mapa)
from api_football_motor_shadow import _fixture
from main_competicoes import BotPremiumDiarioCompeticoes

NOW=datetime(2026,12,4,22,tzinfo=ZoneInfo("Europe/Lisbon"))

def raw(n=1,now=NOW):
    return {"fixture":{"id":n,"date":(now+timedelta(hours=19)).isoformat(),"status":{"short":"NS"}},
        "league":{"id":39,"season":2026,"name":"Premier League","country":"England"},
        "teams":{"home":{"id":1,"name":"Home United"},"away":{"id":2,"name":"Away City"}}}

def op(n=1,now=NOW,tid=10,hid="h1",aid="a2"):
    return {"fixtureId":f"op-{n}","startTime":(now+timedelta(hours=19)).isoformat(),
        "tournamentId":tid,"tournamentName":"Premier League","tournamentCountryName":"England",
        "participant1Name":"Home United","participant2Name":"Away City",
        "participant1Id":hid,"participant2Id":aid}

def row(n,now=NOW,tid=10,oid=None,hid="h1"):
    j=_fixture(raw(n,now))
    i=op(oid if oid is not None else n,now,tid,hid)
    rows,_=_safe_pairs([j],[i],now,(now+timedelta(days=1)).date(),Counter({n:1}))
    return rows[0]

class EvidenceTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path=Path(self.temp.name)/"af_mapa_shadow.sqlite3"

    def test_duplicates_missing_ids_and_country_conflicts(self):
        j=_fixture(raw())
        day=(NOW+timedelta(days=1)).date()
        valid=op()
        self.assertEqual(len(_safe_pairs([j],[valid],NOW,day,Counter({1:1}))[0]),1)
        self.assertFalse(_safe_pairs([j],[valid],NOW,day,Counter({1:2}))[0])
        self.assertFalse(_safe_pairs([j],[valid,{"fixtureId":"op-1"}],NOW,day,Counter({1:1}))[0])
        self.assertFalse(_safe_pairs([j],[dict(valid,tournamentId=None)],NOW,day,Counter({1:1}))[0])
        self.assertFalse(_safe_pairs([j],[dict(valid,tournamentCountryName="France")],NOW,day,Counter({1:1}))[0])
        self.assertFalse(_safe_pairs([j],[dict(valid,participant2Name="Another Team")],NOW,day,Counter({1:1}))[0])
        r=_safe_pairs([j],[dict(valid,participant1Id=None,participant2Id=None)],NOW,day,Counter({1:1}))[0][0]
        self.assertIsNone(r[8])
        self.assertIsNone(r[9])

    def test_distinct_days_and_events_conflict_veto(self):
        with closing(_db(self.path,True)) as db:
            def add(r):
                with db: db.execute("INSERT INTO observations VALUES("+",".join("?" for _ in range(21))+")",r)
            for d in range(3):
                for i in range(2):
                    add(row(1+d*2+i,NOW+timedelta(days=d)))
            s=_stats(db)
            self.assertEqual(s["review"],[(39,"10",6,3,6)])
            self.assertEqual(s["team_review"],2)
            add(row(1,NOW+timedelta(days=4)))
            s=_stats(db)
            self.assertEqual(s["unique"],6)
            self.assertEqual(s["review"][0][3],3)
            add(row(1,NOW+timedelta(days=5),tid=11,oid=999,hid="new-h"))
            s=_stats(db)
            self.assertEqual(s["fixture_conflict"],1)
            self.assertFalse(s["review"])
            self.assertGreater(s["league_conflict"],0)
            # A different league scope does not itself imply a team ID conflict.
            add(row(25,NOW+timedelta(days=6),hid="other-h"))
            self.assertGreater(_stats(db)["team_conflict"],0)

    def test_reschedule_one_fixture_not_multiple_days(self):
        with closing(_db(self.path,True)) as db:
            for d in range(4):
                with db: db.execute("INSERT INTO observations VALUES("+",".join("?" for _ in range(21))+")",row(1,NOW+timedelta(days=d)))
            s=_stats(db)
            self.assertEqual(s["observations"],4)
            self.assertEqual(s["unique"],1)
            self.assertFalse(s["review"])
            self.assertEqual(s["team_review"],0)

    def test_activation_real_catalogue_path_and_no_repeat(self):
        self.assertFalse(devido_mapa(self.path,NOW))
        self.assertIn("não ativado",relatorio_mapa(self.path))
        self.assertFalse(self.path.exists())
        odds=Mock(provider="oddspapi",configurada=True,contexto_operacao=None)
        odds._get_papi.return_value=[op()]
        status={"response":{"subscription":{"active":True,"plan":"pro"},"requests":{"current":1,"limit_day":7500}}}
        with patch.dict("os.environ",{"API_FOOTBALL_KEY":"never_echo"}),patch(
            "api_football_identidade_shadow._pedir",side_effect=[(status,None),({"response":[raw()]},None)]) as af:
            out=executar_mapa(self.path,odds,lambda *a:True,True,NOW,Mock())
            self.assertIn("novas observações 1",out)
            self.assertIn("rondas completas 1",out.lower())
            self.assertNotIn("never_echo",out)
            out=executar_mapa(self.path,odds,lambda *a:True,True,NOW,Mock())
            self.assertIn("zero pedidos repetidos",out)
            self.assertEqual(af.call_count,2)
            odds._get_papi.assert_called_once()
            self.assertEqual(odds._get_papi.call_args.args[0],"/fixtures")
        self.assertFalse(devido_mapa(self.path,NOW))
        self.assertTrue(devido_mapa(self.path,NOW+timedelta(days=1)))

    def test_quota_block_no_http(self):
        odds=Mock(provider="oddspapi",configurada=True)
        with patch("api_football_identidade_shadow._pedir") as af:
            out=executar_mapa(self.path,odds,lambda *a:False,True,NOW)
            self.assertIn("Reserva de quota",out)
            af.assert_not_called()
            odds._get_papi.assert_not_called()

    def test_owner_only_status(self):
        b=BotPremiumDiarioCompeticoes.__new__(BotPremiumDiarioCompeticoes)
        b.username=None
        b.enviar_mensagem=Mock()
        b._e_owner_admin=Mock(side_effect=lambda cid,uid: cid==45 and uid==45)
        b._mapa_shadow_path=Mock(return_value=self.path)
        b.processar_comando(45,"/api_football_mapa_status",user_id=44)
        b.enviar_mensagem.assert_not_called()
        b.processar_comando(45,"/api_football_mapa_status",user_id=45)
        self.assertIn("não ativado",b.enviar_mensagem.call_args.args[1])
        self.assertFalse(self.path.exists())
