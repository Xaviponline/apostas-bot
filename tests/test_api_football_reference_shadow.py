import tempfile
import unittest
from contextlib import closing
from datetime import timedelta
from pathlib import Path
from unittest.mock import Mock

from api_football_reference_shadow import listed_pinnacle,observe,probe,report
from api_football_recovery_odds_shadow import _db
from odds_betano import OddsBetano
from test_api_football_recovery_odds_shadow import J,OP,CAT,M,NOW
from test_api_football_betano_alargado_shadow import payload

def full():
    data=payload(OP,NOW.isoformat())
    b=data["bookmakerOdds"].pop("betano.pt")
    data["bookmakerOdds"]["pinnacle"]=b
    b["markets"]["1"]["outcomes"]["2"]={"players":{"0":{"active":True,"price":1.95,"bookmakerChangedAt":NOW.isoformat()}}}
    return data

class ReferenceTests(unittest.TestCase):
    def test_account_membership_not_coverage(self):
        sub={"is_active":True,"sport_ids":[10],"bookmakers":{"pinnacle":{"has_live_odds":False}}}
        self.assertIs(listed_pinnacle(sub),True)
        self.assertIs(listed_pinnacle(dict(sub,sport_ids=[1])),False)
        self.assertIsNone(listed_pinnacle(dict(sub,is_active=False)))
        self.assertIsNone(listed_pinnacle({}))
        o=OddsBetano(papi_key="test-key")
        o._get_papi=Mock(return_value={"api_key":"private-value","subscriptions":[dict(sub,request_count=1,request_limit=100)]})
        status=o.status_conta()
        self.assertIs(status["pinnacle_football_listed"],True)
        self.assertNotIn("private-value",str(status))
        self.assertEqual(o._get_papi.call_args.args,("/account",{}))
    def test_complete_market_and_exact_identity(self):
        data=full()
        state,q=observe(data,J,OP,M,CAT,NOW)
        self.assertEqual(state,"observada")
        self.assertAlmostEqual(q["prob"],.5)
        self.assertAlmostEqual(q["overround"],2/1.95-1)
        self.assertIsNone(observe(dict(data,participant1Id="wrong"),J,OP,M,CAT,NOW)[1])
        self.assertIsNone(observe(data,J,OP,"Under 3.5 Golos",CAT,NOW)[1])
        data["bookmakerOdds"]["pinnacle"]["markets"]["1"]["outcomes"].pop("2")
        self.assertEqual(observe(data,J,OP,M,CAT,NOW)[0],"mercado incompleto")
    def test_stale_and_duplicate_rejected(self):
        d=full()
        outcomes=d["bookmakerOdds"]["pinnacle"]["markets"]["1"]["outcomes"]
        outcomes["2"]["players"]["0"]["bookmakerChangedAt"]=(NOW-timedelta(minutes=61)).isoformat()
        self.assertIsNone(observe(d,J,OP,M,CAT,NOW)[1])
        d=full()
        m=d["bookmakerOdds"]["pinnacle"]["markets"]["1"]
        m["outcomes"]["2"]["players"]["1"]=dict(m["outcomes"]["2"]["players"]["0"])
        self.assertEqual(observe(d,J,OP,M,CAT,NOW)[0],"seleções ambíguas")
    def test_probe_claim_once_and_no_unknown_entitlement(self):
        t=NOW+timedelta(minutes=75)
        r={"id":1,"day":t.date().isoformat(),"ko":J["timestamp"],"market":M}
        o=Mock(_papi_pinnacle_listed=None)
        with tempfile.TemporaryDirectory() as d,closing(_db(Path(d)/"near")) as db:
            probe(db,r,J,OP,o,CAT,lambda:t,lambda:True,None)
            o._get_papi.assert_not_called()
            o._papi_pinnacle_listed=True
            raw=full()
            for item in raw["bookmakerOdds"]["pinnacle"]["markets"]["1"]["outcomes"].values():
                item["players"]["0"]["bookmakerChangedAt"]=t.isoformat()
            o._get_papi.return_value=raw
            probe(db,r,J,OP,o,CAT,lambda:t,lambda:False,None)
            o._get_papi.assert_not_called()
            probe(db,r,J,OP,o,CAT,lambda:t,lambda:True,None)
            probe(db,r,J,OP,o,CAT,lambda:t,lambda:True,None)
            o._get_papi.assert_called_once()
            self.assertEqual(o._get_papi.call_args.args[1]["bookmakers"],"pinnacle")
            self.assertIn("50.0%",report(db,r["day"]))
