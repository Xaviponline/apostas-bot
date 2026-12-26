"""PB1 authenticated transport contract. Not wired to the live R3 worker.

Only an explicit private Railway service URL is accepted. No redirect, retry,
provider requests, or credential-bearing worker environment.
"""
from datetime import datetime
from math import isfinite
from urllib.parse import urlsplit
import json
import re

from research_lab.pb_handoff import validate_packet,SCHEMA,MAX_BYTES,_date
from research_lab.pb_reference import MODELS,TZ

MAX_ENVELOPE=MAX_BYTES+1024
MAX_REPLY=32768
WORKER_SECONDS=25

def decode(raw,cap):
    if not isinstance(raw,bytes) or len(raw)>cap:raise ValueError("PB1 size")
    def unique(pairs):
        out={}
        for k,v in pairs:
            if k in out:raise ValueError("PB1 duplicate JSON key")
            out[k]=v
        return out
    def invalid(_):
        raise ValueError("PB1 nonfinite JSON")
    return json.loads(raw,object_pairs_hook=unique,parse_constant=invalid)

def encode(obj,cap):
    raw=json.dumps(obj,sort_keys=True,separators=(",",":"),ensure_ascii=False,allow_nan=False).encode("utf-8")
    if len(raw)>cap:raise ValueError("PB1 size")
    return raw

def validate_result(packet,result,now):
    p,_=validate_packet(packet,now)
    if not isinstance(result,dict) or set(result)!={"schema","input_sha256","fit_sha256","computed_at","records"}:
        raise ValueError("PB1 response schema")
    if result["schema"]!=SCHEMA or result["input_sha256"]!=packet["sha256"] or not isinstance(result["fit_sha256"],str) or not re.fullmatch(r"[0-9a-f]{64}",result["fit_sha256"]):
        raise ValueError("PB1 response identity")
    done=_date(result["computed_at"])
    if not _date(p["captured"])<=done<=now.astimezone(TZ):
        raise ValueError("PB1 response time")
    validate_packet(packet,done)
    expected={x["fixture"]["event_id"]:(x["market"],x["rank"],x["r3"],x["w1"]) for x in p["targets"]}
    rows=result["records"]
    if not isinstance(rows,list) or len(rows)!=len(expected):raise ValueError("PB1 response count")
    for x in rows:
        if not isinstance(x,dict) or set(x)!={"event_id","market","rank","r3","w1","pb"}:
            raise ValueError("PB1 record schema")
        if type(x["event_id"]) is not int or type(x["rank"]) is not int or any(type(x[k]) not in (int,float) for k in ("r3","w1")):
            raise ValueError("PB1 record types")
        if expected.pop(x["event_id"],None)!=(x["market"],x["rank"],x["r3"],x["w1"]):
            raise ValueError("PB1 record identity")
        probs=x["pb"]
        if not isinstance(probs,dict) or set(probs)!=set(MODELS) or not all(type(v) in (float,int) and isfinite(v) and 0<v<1 for v in probs.values()):
            raise ValueError("PB1 probabilities")
    if expected:raise ValueError("PB1 missing records")
    return result

def private_url(url):
    u=urlsplit(url)
    if (u.scheme not in ("http","https") or not u.hostname or
            not re.fullmatch(r"[a-z0-9][a-z0-9-]*\.railway\.internal",u.hostname) or
            u.username is not None or u.password is not None or u.path not in ("","/") or
            u.query or u.fragment or (u.port is not None and not 1<=u.port<=65535)):
        raise ValueError("PB1 private Railway URL required")
    return f"{u.scheme}://{u.hostname}"+(f":{u.port}" if u.port is not None else "")

class PBClient:
    def __init__(self,url,token,session=None):
        self.url=private_url(url)
        if not isinstance(token,str) or not token or "\r" in token or "\n" in token:
            raise ValueError("PB1 authentication required")
        self.token=token
        if session is None:
            import requests
            session=requests.Session()
            session.trust_env=False
        self.session=session

    def evaluate(self,packet,clock=None):
        clock=clock or (lambda:datetime.now(TZ))
        validate_packet(packet,clock())
        raw=encode(packet,MAX_ENVELOPE)
        with self.session.post(self.url+"/pb1/evaluate",data=raw,
                headers={"Authorization":"Bearer "+self.token,"Content-Type":"application/json","Accept":"application/json"},
                timeout=(3,WORKER_SECONDS+5),stream=True,allow_redirects=False) as response:
            if response.status_code!=200:raise RuntimeError("PB1 transport rejected")
            data=bytearray()
            for chunk in response.iter_content(chunk_size=4096):
                if len(data)+len(chunk)>MAX_REPLY:raise ValueError("PB1 response too large")
                data.extend(chunk)
        return validate_result(packet,decode(bytes(data),MAX_REPLY),clock())
