import tempfile
import unittest
from contextlib import closing
from datetime import timedelta
from pathlib import Path
from unittest.mock import Mock,patch

from api_football_recovery_auto_shadow import _connect,_freeze,deliver
from api_football_recovery_odds_shadow import step,_pending,_db,status
from api_football_paper_shadow import report
from test_api_football_recovery_odds_shadow import NOW,J,AF,OP,CAT,M,STATUS
from test_api_football_betano_alargado_shadow import payload

class NearPaperTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name)
        self.r3=self.root/"af_r3_recovery_shadow.sqlite3"
        self.first=self.root/"af_r4_quotes_shadow.sqlite3"
        self.near=self.root/"af_r4_near_shadow.sqlite3"
        self.b2=self.root/"b2";self.p2=self.root/"p2"
        self.t=NOW+timedelta(seconds=J["timestamp"]-NOW.timestamp()-2700)
        with closing(_connect(self.r3,True)) as db:
            with db:db.execute("INSERT INTO runs VALUES(?,9,'running')",(NOW.date().isoformat(),))
            _freeze(db,NOW.date(),[({"mercado":M,"probabilidade":.65},J)],NOW,9,lambda:NOW)
            with db:db.execute("UPDATE predictions SET sent=1")
    def capture(self,item=OP):
        odds=Mock(provider="oddspapi",configurada=True,papi_bookmaker="betano.pt",contexto_operacao=None)
        odds._get_papi.side_effect=[[item],payload(item,self.t.isoformat())]
        with patch("api_football_recovery_odds_shadow._cache_info",return_value=(CAT,1,1)),patch.dict(
            "os.environ",{"API_FOOTBALL_KEY":"never_echo"}),patch(
            "api_football_identidade_shadow._pedir",side_effect=[(STATUS,None),({"response":[AF]},None)]) as af:
            args=(self.r3,self.near,self.b2,self.p2,odds,lambda *a:True,lambda:False)
            step(*args,now=self.t,clock=lambda:self.t,first_path=self.first)
            step(*args,now=self.t,clock=lambda:self.t,first_path=self.first)
        return odds,af
    def test_once_and_paper(self):
        self.assertEqual(len(_pending(self.r3,self.near,self.t,True)),1)
        self.assertFalse(_pending(self.r3,self.near,self.t-timedelta(minutes=16),True))
        self.assertFalse(_pending(self.r3,self.near,self.t+timedelta(minutes=16),True))
        odds,af=self.capture()
        self.assertEqual(af.call_count,2)
        self.assertEqual([x.args[0] for x in odds._get_papi.call_args_list],["/fixtures","/odds"])
        self.assertIn("observada: 1",status(self.near,self.t))
        self.assertFalse(self.first.exists())
        self.assertIn("Entradas virtuais: 1 | liquidadas: 0 | pendentes: 1",report(self.root,self.t))
        with closing(_connect(self.r3,True)) as db:
            with db:db.execute("UPDATE predictions SET state='settled',gh=1,ga=0")
        self.assertIn("P/L virtual: +0.95u",report(self.root,self.t))
        self.assertIn("ROI virtual: +95.0%",report(self.root,self.t))
    def test_different_identity_veto_and_first_preserved(self):
        with closing(_db(self.first)) as db:
            with db:db.execute("""INSERT INTO quotes(id,day,attempted,state,observed,price,changed,op,tid,oh,oa,mid,oid)
                VALUES(?,?,?,'observada',?,?,?,?,?,?,?,?,?)""",
                (J["event_id"],NOW.date().isoformat(),NOW.timestamp(),NOW.timestamp(),1.95,NOW.timestamp(),"different","t","h","a","1","1"))
        before=self.first.read_bytes()
        odds,af=self.capture()
        self.assertEqual([x.args[0] for x in odds._get_papi.call_args_list],["/fixtures"])
        self.assertIn("identidade divergente",status(self.near,self.t))
        self.assertEqual(before,self.first.read_bytes())
        self.assertIn("Entradas virtuais: 0",report(self.root,self.t))
    def test_no_retroactive_or_unsent_entry(self):
        with closing(_connect(self.r3,True)) as db:
            with db:db.execute("UPDATE predictions SET sent=0")
        self.assertFalse(_pending(self.r3,self.near,self.t,True))
        self.assertIn("Entradas virtuais: 0",report(self.root,self.t))
        with self.assertRaises(ValueError):
            step(self.r3,self.first,self.b2,self.p2,Mock(),lambda *a:True,lambda:False,now=self.t,first_path=self.first)
