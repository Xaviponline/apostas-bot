import tempfile
import unittest
from contextlib import closing
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import Mock, patch

from fonte_api_football_shadow import TZ
from api_football_recovery_auto_shadow import _connect
from api_football_availability_shadow import audit, _lineup, _injuries, _coverage
from main_competicoes import BotPremiumDiarioCompeticoes

NOW = datetime(2026,12,9,18,tzinfo=TZ)
KO = int((NOW+timedelta(minutes=30)).timestamp())
ROW = {"id":123,"liga":39,"season":2026,"home":1,"away":2,"ko":KO}


def response(rows):
    return {"response":rows,"results":len(rows),"paging":{"current":1,"total":1}}


def lineup(tid):
    return {"team":{"id":tid},"startXI":[{"player":{"id":tid*100+i}} for i in range(11)]}


def injury(pid=11):
    return {"fixture":{"id":123,"timestamp":KO},"league":{"id":39,"season":2026},
            "team":{"id":1},"player":{"id":pid,"type":"Missing Fixture"}}


class AVTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path=Path(self.temp.name)/"r3.sqlite3"

    def test_strict_lineup_and_absence(self):
        self.assertEqual(_lineup({"lineups":[lineup(1),lineup(2)]},ROW),"dois XI observados")
        self.assertEqual(_lineup({"lineups":[lineup(1)]},ROW),"incompletos")
        self.assertEqual(_lineup({"lineups":[lineup(1),lineup(1)]},ROW),"inválidos")
        self.assertIn("não prova zero",_injuries([],ROW,NOW.timestamp()))
        self.assertIn("ausências indicadas 1",_injuries([injury()],ROW,NOW.timestamp()))
        self.assertIn("duplicados",_injuries([injury(),injury()],ROW,NOW.timestamp()))
        self.assertEqual(_injuries([injury()],ROW,KO),"consulta tardia")
        self.assertEqual(_coverage(response([{"league":{"id":39},"seasons":[{"year":2026,
            "coverage":{"fixtures":{"lineups":True},"injuries":False}}]}]),39,2026),(True,False))

    @patch.dict("os.environ",{"API_FOOTBALL_KEY":"fake"})
    @patch("api_football_availability_shadow._pedir")
    def test_pregame_read_only_and_quota(self,pedir):
        self.assertIn("Zero pedidos",audit(self.path,NOW,Mock(),lambda:NOW))
        pedir.assert_not_called()
        with closing(_connect(self.path,True)) as db,db:
            db.execute("""INSERT INTO predictions(id,day,liga,season,home,away,ko,captured,name,league,market,prob,rank)
                VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (123,NOW.date().isoformat(),39,2026,1,2,KO,NOW.timestamp()-3600,
                 "A vs B","League","Under 2.5 Golos",.6,1))
        before=self.path.read_bytes()
        def fake(session,path,key,params=None):
            if path=="/status":
                return {"response":{"subscription":{"active":True},"requests":{"current":10,"limit_day":7500}}},None
            if path=="/leagues":
                return response([{"league":{"id":39},"seasons":[{"year":2026,"coverage":{"fixtures":{"lineups":True},"injuries":True}}]}]),None
            if path=="/fixtures":
                return response([{"fixture":{"id":123,"date":datetime.fromtimestamp(KO,TZ).isoformat(),"status":{"short":"NS"}},
                    "league":{"id":39,"season":2026,"name":"League","country":"Country"},
                    "teams":{"home":{"id":1,"name":"A"},"away":{"id":2,"name":"B"}},
                    "lineups":[lineup(1),lineup(2)]}]),None
            if path=="/injuries":
                return response([injury()]),None
            self.fail(path)
        pedir.side_effect=fake
        out=audit(self.path,NOW,Mock(),lambda:NOW)
        self.assertIn("XI bilaterais: 1/1",out)
        self.assertIn("T-30 min",out)
        self.assertIn("ausências indicadas 1",out)
        self.assertIn("3/8",out)
        self.assertEqual(pedir.call_count,4)
        self.assertEqual(before,self.path.read_bytes())
        pedir.reset_mock()
        pedir.side_effect=None
        pedir.return_value=({"response":{"subscription":{"active":True},"requests":{"current":7490,"limit_day":7500}}},None)
        self.assertIn("Zero pedidos de dados",audit(self.path,NOW,Mock(),lambda:NOW))
        self.assertEqual(pedir.call_count,1)

    def test_private_command(self):
        b=BotPremiumDiarioCompeticoes.__new__(BotPremiumDiarioCompeticoes)
        b.owner_id=b.chat_id=45
        b.username=None
        b.enviar_mensagem=Mock()
        b._h_shadow_path=Mock(return_value=self.path)
        b._iniciar_af_shadow=Mock()
        b.processar_comando(45,"/api_football_disponibilidade_shadow",user_id=44)
        b.processar_comando(46,"/api_football_disponibilidade_shadow",user_id=45)
        b._iniciar_af_shadow.assert_not_called()
        b.processar_comando(45,"/api_football_disponibilidade_shadow",user_id=45)
        b._iniciar_af_shadow.assert_called_once()
