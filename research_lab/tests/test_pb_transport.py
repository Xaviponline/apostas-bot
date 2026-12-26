import asyncio
from copy import deepcopy
from datetime import datetime,timedelta
from pathlib import Path
import sqlite3
import sys
import tempfile
import unittest
from unittest.mock import Mock,MagicMock,patch

from research_lab.pb_reference import TZ,MODELS
from research_lab.pb_handoff import build_packet,SCHEMA
from research_lab.pb_transport import (PBClient,private_url,validate_result,decode,encode,MAX_REPLY)
from research_lab.pb_worker import run_worker
from research_lab.pb_service import execute,ClaimRejected

NOW=datetime(2026,12,27,9,tzinfo=TZ)
START=NOW.date()
END=START+timedelta(days=29)

def packet(event=900,rank=1):
    rows=[dict(event_id=i+1,liga_codigo=39,season=2026,casa_id=1,fora_id=2,
               timestamp=(NOW-timedelta(days=i+1)).timestamp(),status="FT",golos_casa=1,golos_fora=0)
          for i in range(40)]
    j=dict(event_id=event,liga_codigo=39,season=2026,casa_id=1,fora_id=2,
           timestamp=(NOW+timedelta(hours=3)).timestamp(),status="NS")
    return build_packet(rows,[dict(fixture=j,market="Under 2.5 Golos",rank=rank,r3=.66,w1=.61)],
                        league=39,season=2026,cutoff=NOW,observed=NOW,captured=NOW)

def result(p):
    rows=[dict(event_id=x["fixture"]["event_id"],market=x["market"],rank=x["rank"],
               r3=x["r3"],w1=x["w1"],pb={m:.63 for m in MODELS}) for x in p["payload"]["targets"]]
    return dict(schema=SCHEMA,input_sha256=p["sha256"],fit_sha256="a"*64,computed_at=NOW.isoformat(),records=rows)

class PBTransportTests(unittest.TestCase):
    def test_strict_response_and_private_client(self):
        p=packet()
        res=result(p)
        self.assertEqual(validate_result(p,res,NOW),res)
        for key,val in (("r3",.99),("event_id",901),("market","Vitória Casa"),("pb",{m:float("nan") for m in MODELS})):
            bad=deepcopy(res);bad["records"][0][key]=val
            with self.assertRaises(ValueError):validate_result(p,bad,NOW)
        with self.assertRaises(ValueError):validate_result(p,res,NOW+timedelta(hours=3))
        for url in ("https://example.com","http://lab.railway.internal.evil.com","http://u@lab.railway.internal",
                    "http://lab.railway.internal/other","http://lab.railway.internal?x=1"):
            with self.assertRaises(ValueError):private_url(url)
        with self.assertRaises(ValueError):decode(b'{"x":1,"x":2}',100)
        with self.assertRaises(ValueError):decode(b'{"x":NaN}',100)
        session=MagicMock()
        response=session.post.return_value.__enter__.return_value
        response.status_code=200;response.iter_content.return_value=[encode(res,MAX_REPLY)]
        c=PBClient("http://research-lab.railway.internal:8000","fake",session)
        self.assertEqual(c.evaluate(p,clock=lambda:NOW),res)
        self.assertFalse(session.post.call_args.kwargs["allow_redirects"])
        self.assertTrue(session.post.call_args.kwargs["stream"])
        self.assertEqual(session.post.call_args.kwargs["headers"]["Authorization"],"Bearer fake")
        response.status_code=302
        with self.assertRaises(RuntimeError):c.evaluate(p,clock=lambda:NOW)

    def test_worker_process_limits_and_environment(self):
        p=packet()
        proc=Mock(returncode=0,stdout=encode(result(p),MAX_REPLY))
        with patch("research_lab.pb_worker.subprocess.run",return_value=proc) as call,patch.dict(
                "os.environ",{"API_FOOTBALL_KEY":"never_echo","LAB_INGEST_TOKEN":"never_echo"}):
            self.assertEqual(run_worker(p,sys.executable,clock=lambda:NOW),result(p))
        args=call.call_args
        self.assertEqual(args.kwargs["timeout"],25)
        self.assertIn("-I",args.args[0])
        self.assertNotIn("never_echo",str(args.kwargs["env"]))
        self.assertEqual(args.kwargs["env"]["OPENBLAS_NUM_THREADS"],"1")

    def test_durable_claims_window_quota_and_failure(self):
        with tempfile.TemporaryDirectory() as d:
            path=Path(d)/"pb.sqlite"
            worker=Mock(side_effect=lambda p,python,clock:result(p))
            p=packet()
            self.assertEqual(execute(p,path,"unused",START,END,lambda:NOW,worker),result(p))
            with self.assertRaises(ClaimRejected):execute(p,path,"unused",START,END,lambda:NOW,worker)
            with self.assertRaises(ClaimRejected):execute(packet(901,1),path,"unused",START,END,lambda:NOW,worker)
            with self.assertRaises(ClaimRejected):execute(packet(901,2),path,"unused",START-timedelta(days=1),END-timedelta(days=1),lambda:NOW,worker)
            fail=Mock(side_effect=RuntimeError("test"))
            with self.assertRaises(RuntimeError):execute(packet(902,2),path,"unused",START,END,lambda:NOW,fail)
            with self.assertRaises(ClaimRejected):execute(packet(902,2),path,"unused",START,END,lambda:NOW,worker)
            for rank in range(3,13):
                execute(packet(900+rank,rank),path,"unused",START,END,lambda:NOW,worker)
            # Even a new event with a used rank is blocked; failed attempts count.
            with self.assertRaises(ClaimRejected):execute(packet(999,12),path,"unused",START,END,lambda:NOW,worker)
            with sqlite3.connect(path) as db:
                self.assertEqual(db.execute("SELECT COUNT(*) FROM targets").fetchone()[0],12)
                self.assertEqual(db.execute("SELECT COUNT(*) FROM claims WHERE state='failed'").fetchone()[0],1)
            self.assertEqual(fail.call_count,1)
            self.assertEqual(worker.call_count,11)

    def test_endpoint_inactive_and_auth_before_body(self):
        from fastapi import HTTPException
        from research_lab import api
        req=Mock()
        with patch.object(api,"config",Mock(ingest_token="fake")),patch.dict("os.environ",{"PB1_TRANSPORT_ENABLED":"0"}):
            with self.assertRaises(HTTPException) as auth:
                asyncio.run(api.pb1_evaluate(req,"Bearer wrong"))
            self.assertEqual(auth.exception.status_code,401)
            with self.assertRaises(HTTPException) as inactive:
                asyncio.run(api.pb1_evaluate(req,"Bearer fake"))
            self.assertEqual(inactive.exception.status_code,503)
        req.stream.assert_not_called()
