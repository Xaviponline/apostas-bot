import tempfile
import unittest
from contextlib import closing
from datetime import datetime,timedelta
from pathlib import Path
from unittest.mock import Mock,patch

from fonte_api_football_shadow import TZ
from api_football_motor_shadow import _fixture
from api_football_betano_alargado_shadow import _catalog,_inspect
from api_football_recovery_auto_shadow import _connect,_freeze,deliver
from api_football_recovery_odds_shadow import _quote,step,describe,status
from test_api_football_mapa_shadow import raw,op
from test_api_football_betano_alargado_shadow import market,payload

NOW=datetime(2026,12,7,9,5,tzinfo=TZ)
BASE=NOW-timedelta(hours=17)
AF=raw(1,BASE)
J=_fixture(AF)
OP=op(1,BASE)
CAT=_catalog([market()])
M="Under 2.5 Golos"
STATUS={"response":{"subscription":{"active":True,"plan":"pro"},"requests":{"current":1,"limit_day":7500}}}

class RecoveryOddsTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        root=Path(self.temp.name)
        self.r3=root/"r3";self.r4=root/"r4";self.b2=root/"b2";self.p2=root/"p2"
        with closing(_connect(self.r3,True)) as db:
            with db:db.execute("INSERT INTO runs VALUES(?,9,'running')",(NOW.date().isoformat(),))
            _freeze(db,NOW.date(),[({"mercado":M,"probabilidade":.65},J)],NOW,9,lambda:NOW)

    def test_strict_quote_and_unchanged_B2_result(self):
        data=payload(OP,NOW.isoformat())
        st,q=_quote(data,J,OP,M,CAT,NOW)
        self.assertEqual(st,"observada")
        self.assertEqual(q[1],1.95)
        self.assertEqual(q[2],NOW.timestamp())
        self.assertEqual(_inspect(data,J,OP,NOW,CAT)[4],{M})
        self.assertIsNone(_quote(payload(OP,(NOW-timedelta(minutes=61)).isoformat()),J,OP,M,CAT,NOW)[1])
        self.assertIsNone(_quote(payload(OP,(NOW+timedelta(seconds=1)).isoformat()),J,OP,M,CAT,NOW)[1])
        self.assertIsNone(_quote(payload(OP),J,OP,M,CAT,NOW)[1])
        self.assertIsNone(_quote(dict(data,participant1Id=None),J,OP,M,CAT,NOW)[1])
        self.assertIsNone(_quote(dict(data,startTime=None),J,OP,M,CAT,NOW)[1])
        self.assertIsNone(_quote(dict(data,startTime=(NOW+timedelta(hours=2,minutes=6)).isoformat()),J,OP,M,CAT,NOW)[1])
        players=data["bookmakerOdds"]["betano.pt"]["markets"]["1"]["outcomes"]["1"]["players"]
        players["extra"]=dict(players["0"])
        self.assertEqual(_quote(data,J,OP,M,CAT,NOW),("mercado ambíguo",None))

    def test_extra_markets_are_opt_in_and_explicit(self):
        over=payload(OP,NOW.isoformat())
        m=over["bookmakerOdds"]["betano.pt"]["markets"]["1"]
        m["outcomes"]["2"]=m["outcomes"].pop("1")
        self.assertNotIn("Over 2.5 Golos",_inspect(over,J,OP,NOW,CAT)[3])
        self.assertEqual(_quote(over,J,OP,"Over 2.5 Golos",CAT,NOW)[0],"observada")
        dc=_catalog([dict(market(),marketName="Double Chance",handicap=None,
                          outcomes=[{"outcomeId":1,"outcomeName":"Home or Draw"}])])
        self.assertEqual(_quote(payload(OP,NOW.isoformat()),J,OP,"1X (Casa ou Empate)",dc,NOW)[0],"observada")
        self.assertIsNone(_quote(payload(OP,NOW.isoformat()),J,OP,"X2 (Empate ou Fora)",dc,NOW)[1])

    def test_real_catalogue_path_durable_quote_and_delivery(self):
        odds=Mock(provider="oddspapi",configurada=True,papi_bookmaker="betano.pt",contexto_operacao=None)
        odds._get_papi.side_effect=[[OP],payload(OP,NOW.isoformat())]
        args=(self.r3,self.r4,self.b2,self.p2,odds,lambda *a:True,lambda:False)
        with patch("api_football_recovery_odds_shadow._cache_info",return_value=(CAT,1,1)),patch.dict(
            "os.environ",{"API_FOOTBALL_KEY":"never_echo"}),patch(
            "api_football_identidade_shadow._pedir",side_effect=[(STATUS,None),({"response":[AF]},None)]) as af:
            step(*args,now=NOW,clock=lambda:NOW)
            step(*args,now=NOW,clock=lambda:NOW)
            self.assertEqual(af.call_count,2)
            self.assertEqual([x.args[0] for x in odds._get_papi.call_args_list],["/fixtures","/odds"])
        self.assertIn("observada: 1",status(self.r4,NOW))
        send=Mock()
        self.assertTrue(deliver(self.r3,NOW,send,quote=lambda r,t:describe(self.r4,r,t)))
        msg=send.call_args.args[0]
        self.assertIn("1.95",msg)
        self.assertIn("atinge limiar teórico de 5%",msg)
        self.assertIn("não confirmado no site",msg)
        self.assertFalse(deliver(self.r3,NOW,send))
        with closing(_connect(self.r3)) as db:
            r=db.execute("SELECT * FROM predictions").fetchone()
            self.assertIn("fora da janela",describe(self.r4,r,NOW+timedelta(minutes=11)))
            self.assertEqual(r["prob"],.65)

    def test_priority_and_missing_cache_do_not_block_analysis(self):
        odds=Mock(provider="oddspapi",configurada=True,papi_bookmaker="betano.pt",contexto_operacao=None)
        step(self.r3,self.r4,self.b2,self.p2,odds,lambda *a:True,lambda:True,now=NOW)
        self.assertFalse(self.r4.exists())
        with patch("api_football_recovery_odds_shadow._cache_info",return_value=({},None,0)):
            step(self.r3,self.r4,self.b2,self.p2,odds,lambda *a:True,lambda:False,now=NOW)
        odds._get_papi.assert_not_called()
        send=Mock()
        self.assertTrue(deliver(self.r3,NOW,send,quote=lambda r,t:describe(self.r4,r,t)))
        self.assertIn("Sem odd Betano validada",send.call_args.args[0])

    def test_identity_diagnostic_does_not_query_unmatched_prices(self):
        odds=Mock(provider="oddspapi",configurada=True,papi_bookmaker="betano.pt",contexto_operacao=None)
        odds._get_papi.return_value=[dict(OP,participant2Name="Unrelated FC")]
        with patch("api_football_recovery_odds_shadow._cache_info",return_value=(CAT,1,1)),patch.dict(
            "os.environ",{"API_FOOTBALL_KEY":"never_echo"}),patch(
            "api_football_identidade_shadow._pedir",side_effect=[(STATUS,None),({"response":[AF]},None)]):
            step(self.r3,self.r4,self.b2,self.p2,odds,lambda *a:True,lambda:False,now=NOW,clock=lambda:NOW)
        self.assertEqual([x.args[0] for x in odds._get_papi.call_args_list],["/fixtures"])
        result=status(self.r4,NOW)
        self.assertIn("identidade não comprovada: 1",result)
        self.assertIn("pista de uma equipa; não validada",result)
        self.assertIn("Unrelated FC",result)
