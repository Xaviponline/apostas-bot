import tempfile
import unittest
from contextlib import closing
from datetime import datetime,timedelta
from pathlib import Path
from unittest.mock import Mock,patch

from fonte_api_football_shadow import TZ
from api_football_recovery_auto_shadow import _connect
from api_football_availability_archive_shadow import (
    DB_NAME,MAX_CALLS,LATE25_START,_db,_window,_xi_data,_xi_summary,collect,due,report)
from backups_locais import CopiasSeguranca
from main_competicoes import BotPremiumDiarioCompeticoes

NOW=datetime(2026,12,9,18,30,tzinfo=TZ)
KO=int((NOW+timedelta(hours=1)).timestamp())
ROW={"id":123,"liga":39,"season":2026,"home":1,"away":2,"ko":KO}


def response(rows):
    return {"response":rows,"results":len(rows),"paging":{"current":1,"total":1}}


def lineup(tid):
    return {"team":{"id":tid},"startXI":[{"player":{"id":tid*100+i,"name":"not stored"}} for i in range(11)]}


def fixture():
    return {"fixture":{"id":123,"date":datetime.fromtimestamp(KO,TZ).isoformat(),"status":{"short":"NS"}},
            "league":{"id":39,"season":2026,"name":"League","country":"Country"},
            "teams":{"home":{"id":1,"name":"A"},"away":{"id":2,"name":"B"}},
            "lineups":[lineup(1),lineup(2)]}


def injury():
    return {"fixture":{"id":123,"timestamp":KO},"league":{"id":39,"season":2026},
            "team":{"id":1},"player":{"id":100,"type":"Missing Fixture","reason":"not stored"}}


class AV2Tests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name)
        self.r3=self.root/"af_r3_recovery_shadow.sqlite3"
        self.path=self.root/DB_NAME
        with closing(_connect(self.r3,True)) as db,db:
            db.execute("""INSERT INTO predictions(id,day,liga,season,home,away,ko,captured,name,league,market,prob,rank)
                VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (123,NOW.date().isoformat(),39,2026,1,2,KO,NOW.timestamp()-3600,
                 "A vs B","League","Under 2.5 Golos",.6,1))

    def fake(self,session,path,key,params=None):
        if path=="/status":
            return {"response":{"subscription":{"active":True,"plan":"Pro"},"requests":{"current":10,"limit_day":7500}}},None
        if path=="/leagues":
            return response([{"league":{"id":39},"seasons":[{"year":2026,"coverage":{"fixtures":{"lineups":True},"injuries":True}}]}]),None
        if path=="/fixtures":
            return response([fixture()]),None
        if path=="/injuries":
            return response([injury()]),None
        self.fail(path)

    @patch.dict("os.environ",{"API_FOOTBALL_KEY":"fake"})
    @patch("api_football_availability_archive_shadow._pedir")
    def test_two_windows_append_cache_and_no_write_to_r3(self,pedir):
        pedir.side_effect=self.fake
        before=self.r3.read_bytes()
        self.assertTrue(due(self.r3,self.path,NOW))
        self.assertIn("XI bilaterais 1",collect(self.r3,self.path,NOW,Mock(),lambda:NOW))
        self.assertEqual(pedir.call_count,4)
        self.assertFalse(due(self.r3,self.path,NOW))
        self.assertIn("Zero pedidos",collect(self.r3,self.path,NOW,Mock(),lambda:NOW))
        late=NOW+timedelta(minutes=30)
        self.assertTrue(due(self.r3,self.path,late))
        self.assertIn("XI bilaterais 1",collect(self.r3,self.path,late,Mock(),lambda:late))
        self.assertEqual(pedir.call_count,7)
        with closing(_db(self.path)) as db:
            rows=db.execute("SELECT * FROM observations ORDER BY xi_time").fetchall()
            self.assertEqual([r["window"] for r in rows],["early","late"])
            self.assertEqual([r["xi_time"] for r in rows],[NOW.timestamp(),late.timestamp()])
            self.assertTrue(all(r["xi_time"]<KO and len(r["xi_hash"])==64 for r in rows))
            self.assertTrue(all("not stored" not in r["xi_json"]+r["inj_json"] for r in rows))
        stored=self.path.read_bytes()
        self.assertIn("conflitos titular/ausência 2",report(self.path))
        self.assertIn("XI completos nas duas janelas 1",report(self.path))
        self.assertEqual(stored,self.path.read_bytes())
        self.assertEqual(before,self.r3.read_bytes())
        self.assertIn(DB_NAME,CopiasSeguranca.FICHEIROS)

    @patch.dict("os.environ",{"API_FOOTBALL_KEY":"fake"})
    @patch("api_football_availability_archive_shadow._pedir")
    def test_quota_and_daily_claim(self,pedir):
        pedir.return_value=({"response":{"subscription":{"active":True,"plan":"Pro"},"requests":{"current":7490,"limit_day":7500}}},None)
        self.assertIn("zero pedidos pagos",collect(self.r3,self.path,NOW,Mock(),lambda:NOW))
        self.assertFalse(due(self.r3,self.path,NOW))
        self.assertEqual(pedir.call_count,1)
        with closing(_db(self.path,True)) as db,db:
            db.executemany("INSERT INTO calls(day,started,endpoint) VALUES(?,?,?)",
                           [(NOW.date().isoformat(),NOW.timestamp(),"/fixtures")]*MAX_CALLS)
        self.assertFalse(due(self.r3,self.path,NOW+timedelta(minutes=30)))
        self.assertIn("sem observação 1",report(self.path))

    @patch.dict("os.environ",{"API_FOOTBALL_KEY":"fake"})
    @patch("api_football_availability_archive_shadow._pedir")
    def test_diagnostics_missing_and_unverified_without_extra_requests(self,pedir):
        def fake(session,path,key,params=None):
            if path=="/fixtures":
                item=fixture()
                item["lineups"]=[]
                if clock[0]!=NOW:
                    item["teams"]["away"]["id"]=99
                return response([item]),None
            return self.fake(session,path,key,params)
        clock=[NOW]
        pedir.side_effect=fake
        first=collect(self.r3,self.path,NOW,Mock(),lambda:clock[0])
        self.assertIn("não observados: 1",first)
        self.assertIn("T-60.0..60.0 min",first)
        self.assertEqual(pedir.call_count,4)
        clock[0]=NOW+timedelta(minutes=30)
        second=collect(self.r3,self.path,clock[0],Mock(),lambda:clock[0])
        self.assertIn("não verificado: 1",second)
        self.assertIn("sem hora XI verificada",second)
        self.assertEqual(pedir.call_count,6)
        before=self.path.read_bytes()
        status=report(self.path)
        self.assertIn("não observados: 1",status)
        self.assertIn("não verificado: 1",status)
        self.assertEqual(before,self.path.read_bytes())
        self.assertEqual(pedir.call_count,6)

    def test_summary_separates_windows(self):
        rows=[dict(window="early",xi_state="incompletos",ko=KO,xi_time=KO-3600),
              dict(window="early",xi_state="inválidos",ko=KO,xi_time=KO-3300),
              dict(window="late",xi_state="não verificado",ko=KO,xi_time=None)]
        lines=_xi_summary(rows)
        self.assertEqual(len(lines),2)
        self.assertIn("incompletos: 1",lines[0])
        self.assertIn("inválidos: 1",lines[0])
        self.assertIn("T-55.0..60.0 min",lines[0])
        self.assertIn("hora verificada 0/1",lines[1])
        self.assertEqual(_xi_summary([]),[])

    def test_late25_cutover_and_boundaries(self):
        old=ROW
        self.assertEqual(_window(old,KO-40*60),"late")
        new=dict(ROW,ko=int(LATE25_START.timestamp())+12*3600)
        ko=new["ko"]
        self.assertEqual(_window(new,ko-75*60),"early")
        self.assertIsNone(_window(new,ko-40*60))
        self.assertIsNone(_window(new,ko-25*60-1))
        self.assertEqual(_window(new,ko-25*60),"late25")
        self.assertEqual(_window(new,ko-15*60),"late25")
        self.assertIsNone(_window(new,ko-15*60+1))

    @patch.dict("os.environ",{"API_FOOTBALL_KEY":"fake"})
    @patch("api_football_availability_archive_shadow._pedir")
    def test_new_window_no_duplicate_or_extra_requests(self,pedir):
        ko=int(LATE25_START.timestamp())+12*3600
        early=datetime.fromtimestamp(ko-3600,TZ)
        late=datetime.fromtimestamp(ko-25*60,TZ)
        with closing(_connect(self.r3,True)) as db,db:
            db.execute("UPDATE predictions SET day=?,ko=?,captured=? WHERE id=123",
                       (early.date().isoformat(),ko,early.timestamp()-3600))
        def fake(session,path,key,params=None):
            if path=="/fixtures":
                item=fixture()
                item["fixture"]["date"]=datetime.fromtimestamp(ko,TZ).isoformat()
                return response([item]),None
            if path=="/injuries":
                item=injury()
                item["fixture"]["timestamp"]=ko
                return response([item]),None
            return self.fake(session,path,key,params)
        pedir.side_effect=fake
        self.assertIn("XI bilaterais 1",collect(self.r3,self.path,early,Mock(),lambda:early))
        self.assertFalse(due(self.r3,self.path,datetime.fromtimestamp(ko-40*60,TZ)))
        self.assertTrue(due(self.r3,self.path,late))
        self.assertIn("XI bilaterais 1",collect(self.r3,self.path,late,Mock(),lambda:late))
        self.assertEqual(pedir.call_count,7)
        self.assertFalse(due(self.r3,self.path,late))
        self.assertIn("Pares verificados T-25..15: 1 | ambos 1",report(self.path))
        with closing(_db(self.path)) as db:
            self.assertEqual({r[0] for r in db.execute("SELECT window FROM claims")},{"early","late25"})

    def test_existing_late_claim_blocks_new_late(self):
        ko=int(LATE25_START.timestamp())+12*3600
        late=datetime.fromtimestamp(ko-25*60,TZ)
        with closing(_connect(self.r3,True)) as db,db:
            db.execute("UPDATE predictions SET day=?,ko=?,captured=? WHERE id=123",
                       (late.date().isoformat(),ko,late.timestamp()-3600))
        with closing(_db(self.path,True)) as db,db:
            db.execute("INSERT INTO claims VALUES(?,?,?,?)",(123,"late",NOW.date().isoformat(),NOW.timestamp()))
        self.assertFalse(due(self.r3,self.path,late))

    def test_actual_cutoff_and_mismatch(self):
        self.assertEqual(_xi_data(fixture(),ROW,NOW.timestamp(),"early")[0],"dois XI observados")
        self.assertIsNone(_xi_data(fixture(),ROW,KO,"late")[1])
        self.assertIsNone(_xi_data(fixture(),ROW,NOW.timestamp(),"late")[1])
        self.assertIsNone(_xi_data(fixture(),dict(ROW,away=3),NOW.timestamp(),"early")[1])

    def test_private_status(self):
        b=BotPremiumDiarioCompeticoes.__new__(BotPremiumDiarioCompeticoes)
        b.owner_id=45;b.chat_id=-100123;b.username=None
        b.enviar_mensagem=Mock()
        b._h_shadow_path=Mock(return_value=self.root/"h")
        b.processar_comando(-100123,"/api_football_av2_status",user_id=45)
        b.enviar_mensagem.assert_not_called()
        b.processar_comando(45,"/api_football_av2_status",user_id=45)
        self.assertIn("Ainda sem recolhas",b.enviar_mensagem.call_args.args[1])
        self.assertFalse(self.path.exists())
