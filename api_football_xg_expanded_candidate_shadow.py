"""XG3E: independent prospective candidate for the additional 14 leagues."""
from datetime import datetime
from pathlib import Path
from fonte_api_football_shadow import TZ
from api_football_xg_candidate_shadow import Policy,due as candidate_due,collect as candidate_collect,report as candidate_report
from api_football_xg_expansion_shadow import roster,CAP

DB_NAME="af_xg3e_shadow.sqlite3"
START=datetime(2026,12,11,tzinfo=TZ)
END=datetime(2027,1,10,tzinfo=TZ)
REVIEW=datetime(2027,1,17,tzinfo=TZ)

def policy(archive):
    return Policy("XG3E-50-v1","XG3E",START,END,REVIEW,roster(archive),241)

def due(r3,archive,path,now):
    p=policy(archive)
    return len(p.leagues)==CAP and candidate_due(r3,path,now,p)

def collect(r3,archive,path,now=None,clock=None):
    p=policy(archive)
    if len(p.leagues)!=CAP:
        return "🧠 XG3E — universo ainda não congelado. Zero pedidos."
    return candidate_collect(r3,archive,path,now,clock,p)

def report(r3,archive,path,now=None):
    return candidate_report(r3,path,now,policy(archive))
