import json
import tempfile
import unittest
from contextlib import closing
from datetime import datetime,timedelta
from pathlib import Path
from unittest.mock import Mock,patch

from fonte_api_football_shadow import TZ
from api_football_recovery_auto_shadow import _connect
from api_football_xg_archive_shadow import _db,LEAGUES,SEASON,VERSION
from api_football_xg_candidate_shadow import ORIGINAL,_market,candidate as calc
from api_football_xg_expansion_shadow import (
    DB_NAME,START,CAP,MAX_CALLS,collect,due,report,roster,_select_roster)
from api_football_xg_expanded_candidate_shadow import (
    DB_NAME as CANDIDATE,START as CSTART,policy,collect as predict,report as candidate_report)
from backups_locais import CopiasSeguranca
from main_competicoes import BotPremiumDiarioCompeticoes

NOW=START+timedelta(minutes=10)
CAND_NOW=CSTART+timedelta(hours=9,minutes=10)
MARKET="Under 3.5 Golos"
LIGA=9999
YEAR=2025

def response(rows):
    return {"response":rows,"results":len(rows),"paging":{"current":1,"total":1}}

def fixture(l,s,i):
    return {"fixture":{"id":l*10000+i,"date":(NOW-timedelta(days=2+i%40)).isoformat(),
                       "status":{"short":"FT"}},
            "league":{"id":l,"season":s,"name":"League","country":"Country"},
            "teams":{"home":{"id":l*100+1,"name":"Home"},
                     "away":{"id":l*100+2,"name":"Away"}},
            "score":{"fulltime":{"home":2,"away":1}},
            "statistics":[{"team":{"id":l*100+1},"statistics":[{"type":"expected_goals","value":"1.20"}]},
                          {"team":{"id":l*100+2},"statistics":[{"type":"expected_goals","value":0}]}]}


class ExpansionTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name)
        self.r3=self.root/"af_r3_recovery_shadow.sqlite3"
        self.path=self.root/DB_NAME
        self.cpath=self.root/CANDIDATE
        self.original=self.root/"af_xg2_shadow.sqlite3"
        with closing(_db(self.original,True)):
            pass
        self.add_prediction(1,NOW-timedelta(days=1),LIGA,YEAR)
        self.add_prediction(2,NOW-timedelta(days=2),LIGA,YEAR)
        self.add_prediction(3,NOW-timedelta(days=1),39,SEASON)
        # Later capture must never influence the roster.
        self.add_prediction(4,CAND_NOW,8888,2026)

    def add_prediction(self,i,cutoff,l,s):
        day=cutoff.date().isoformat()
        ko=(cutoff+timedelta(hours=1)).timestamp()
        with closing(_connect(self.r3,True)) as db,db:
            db.execute("INSERT OR IGNORE INTO runs VALUES(?,9,'complete')",(day,))
            db.execute("""INSERT INTO predictions(id,day,liga,season,home,away,ko,captured,name,league,market,prob,rank)
                VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (i,day,l,s,l*100+1,l*100+2,ko,cutoff.timestamp(),"A vs B","League",MARKET,.65,1))
            p=json.dumps({MARKET:_market(1.6,1.1,MARKET)})
            db.execute("INSERT INTO weighted_w1 VALUES(?,?,?,?,?,?,?,?,?,?)",
                (i,"W1",cutoff.timestamp(),p,1.6,1.1,100,60.,8.,8.))

    def fake(self,session,path,key,params=None):
        if path=="/status":
            return {"response":{"subscription":{"active":True,"plan":"Pro"},
                                "requests":{"current":10,"limit_day":7500}}},None
        if "league" in params:
            l,s=params["league"],params["season"]
            return response([fixture(l,s,i) for i in range(1,61)]),None
        ids=[int(x) for x in params["ids"].split("-")]
        self.assertLessEqual(len(ids),20)
        pairs=dict(_select_roster(self.r3))
        return response([fixture(x//10000,pairs[x//10000],x%10000) for x in ids]),None

    @patch.dict("os.environ",{"API_FOOTBALL_KEY":"fake"})
    @patch("api_football_xg_archive_shadow._pedir")
    def test_expansion_bounded_and_original_untouched(self,pedir):
        pedir.side_effect=self.fake
        before=(self.r3.read_bytes(),self.original.read_bytes())
        pairs=_select_roster(self.r3)
        self.assertEqual(len(pairs),CAP)
        self.assertEqual(pairs[0],(LIGA,YEAR))
        self.assertTrue(all(l not in LEAGUES and l!=8888 for l,s in pairs))
        self.assertFalse(due(self.r3,self.path,START-timedelta(seconds=1)))
        self.assertTrue(due(self.r3,self.path,NOW))
        out=collect(self.r3,self.path,NOW,Mock(),lambda:NOW)
        self.assertIn("Ligas consultadas 14/14",out)
        self.assertIn("xG bilateral 600",out)
        self.assertIn("Pedidos 44/44 | estado complete",out)
        self.assertEqual(pedir.call_count,MAX_CALLS+1)
        self.assertEqual(roster(self.path),pairs)
        self.assertFalse(due(self.r3,self.path,NOW))
        self.assertEqual(before,(self.r3.read_bytes(),self.original.read_bytes()))
        old=self.path.read_bytes()
        self.assertIn("Universo congelado: 14/14",report(self.path))
        self.assertEqual(self.path.read_bytes(),old)
        self.assertIn(DB_NAME,CopiasSeguranca.FICHEIROS)
        self.assertIn(CANDIDATE,CopiasSeguranca.FICHEIROS)

        # Real prospective forecast on a new R3 capture; XG3 original excludes it.
        self.add_prediction(5,CAND_NOW-timedelta(minutes=2),LIGA,YEAR)
        from api_football_xg_candidate_shadow import _rows
        rows=_rows(self.r3,self.cpath,CAND_NOW,policy(self.path))
        row=next(r for r in rows if r["id"]==5)
        self.assertEqual(calc(self.path,row,ORIGINAL)[0],"liga/época fora XG2")
        self.assertEqual(calc(self.path,row,policy(self.path))[0],"observada")
        pre=(self.r3.read_bytes(),self.path.read_bytes(),self.original.read_bytes())
        result=predict(self.r3,self.path,self.cpath,CAND_NOW,lambda:CAND_NOW)
        self.assertIn("observada 1",result)
        self.assertIn("XG3E",result)
        self.assertEqual(pre,(self.r3.read_bytes(),self.path.read_bytes(),self.original.read_bytes()))
        self.assertIn("pendentes 1",candidate_report(self.r3,self.path,self.cpath,CAND_NOW))
        self.assertEqual(pedir.call_count,MAX_CALLS+1)

    def test_private_status(self):
        b=BotPremiumDiarioCompeticoes.__new__(BotPremiumDiarioCompeticoes)
        b.owner_id=45;b.chat_id=-100123;b.username=None
        b.enviar_mensagem=Mock()
        b._h_shadow_path=Mock(return_value=self.root/"h")
        for cmd in ("/api_football_xg2e_status","/api_football_xg3e_status"):
            b.enviar_mensagem.reset_mock()
            b.processar_comando(-100123,cmd,user_id=45)
            b.enviar_mensagem.assert_not_called()
            b.processar_comando(45,cmd,user_id=45)
            self.assertIn("Ainda sem",b.enviar_mensagem.call_args.args[1])
