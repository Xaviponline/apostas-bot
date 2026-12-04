"""Read-only readiness inventory for independent API-Football H1 pipeline.
No odds, forecasts generated, promotion, cross-provider ID joins, writes or HTTP.
"""
from collections import Counter
from contextlib import closing
from datetime import datetime,timedelta
from math import isfinite
from pathlib import Path
import json
import sqlite3

from fonte_api_football_shadow import TZ
from api_football_h_shadow import VERSION
from api_football_h_coorte import MODELS,MIN_LEAD
from api_football_forca_shadow import UNIVERSO

def _valid(row):
    try:
        if not all(type(row[k]) is int and row[k]>0 for k in ("id","liga","season","home","away")):return False
        if row["liga"] not in UNIVERSO or row["home"]==row["away"]:return False
        if not all(type(row[k]) in (int,float) and isfinite(row[k]) for k in ("ko","captured")):return False
        if row["ko"]-row["captured"]<MIN_LEAD:return False
        ko=datetime.fromtimestamp(row["ko"],TZ)
        captured=datetime.fromtimestamp(row["captured"],TZ)
        if ko.date().isoformat()!=row["day"] or captured.date()+timedelta(days=1)!=ko.date():return False
        p=json.loads(row["probs"])
        if set(p)!=set(MODELS):return False
        for v in p.values():
            if not isinstance(v,list) or len(v)!=7 or not all(type(x) in (float,int) and isfinite(x) and 0<=x<=1 for x in v):return False
            if abs(sum(v[4:])-1)>1e-6 or v[0]>v[1]+1e-9:return False
        return True
    except (ValueError,TypeError,KeyError,OverflowError,OSError):return False

def report(path,previsoes,agora=None):
    now=agora or datetime.now(TZ)
    if now.utcoffset() is None:return "⛔ Data sem fuso."
    now=now.astimezone(TZ)
    days=[now.date().isoformat(),(now.date()+timedelta(days=1)).isoformat()]
    lines=["🛡️ TRANSIÇÃO API-FOOTBALL — R1 SHADOW",
        "🔒 Inventário local; zero HTTP, odds, novas previsões ou alterações."]
    for day in days:
        rows=[p for p in previsoes if isinstance(p,dict) and p.get("data_jogo")==day and p.get("modelo_versao")=="V1.2"]
        future=sum(p.get("estado")=="pendente" and type(p.get("timestamp_jogo")) in (int,float) and p["timestamp_jogo"]>now.timestamp() for p in rows)
        lines.append(f"📆 {day} | V1.2 oficial: {len(rows)} registos, {future} pendentes futuros")
    if not Path(path).is_file():
        return "\n".join(lines+["⚠️ Coorte H inexistente; alternativa ainda não demonstrada no volume."])
    try:
        with closing(sqlite3.connect(Path(path).resolve().as_uri()+"?mode=ro",uri=True,timeout=5)) as db:
            db.row_factory=sqlite3.Row
            v=db.execute("SELECT v FROM meta WHERE k='version'").fetchone()
            if v is None or v[0]!=VERSION:return "\n".join(lines+["⛔ Versão H incompatível."])
            start=db.execute("SELECT v FROM meta WHERE k='start'").fetchone()
            states=Counter({r[0]:r[1] for r in db.execute("SELECT state,count(*) FROM predictions GROUP BY state")})
            lines.append(f"🧪 H1 desde {start[0] if start else '?'} | liquidados {states['settled']} | pendentes {states['pending']} | anulados {states['void']} | expirados {states['expired']}")
            runs=db.execute("SELECT day,state FROM runs ORDER BY day DESC LIMIT 2").fetchall()
            lines.append("📋 Últimas rondas H: "+(", ".join(f"{r['day']} {r['state']}" for r in runs) or "nenhuma"))
            for day in days:
                rows=db.execute("SELECT * FROM predictions WHERE day=?",(day,)).fetchall()
                valid=[r for r in rows if _valid(r)]
                pending=[r for r in valid if r["state"]=="pending" and r["captured"]<=now.timestamp()<r["ko"]]
                leagues=len({r["liga"] for r in pending})
                lines.append(f"📆 {day} | H1 congelados {len(rows)} | válidos {len(valid)} | pendentes futuros {len(pending)} | ligas {leagues} | capacidade bruta de 20: {'sim' if len(pending)>=20 else 'não'}")
                if len(valid)!=len(rows):lines.append(f"⚠️ {len(rows)-len(valid)} registos fora das regras de prontidão.")
    except (sqlite3.Error,ValueError,TypeError,OSError):
        return "\n".join(lines+["⚠️ Base H indisponível em leitura; nenhuma conclusão."])
    lines.extend(["⚠️ Capacidade bruta não comprova qualidade, odds, cobertura ou identidade cruzada; kickoff/estado podem ter mudado desde a captura.",
        "🔒 IDs API-Football permanecem separados dos IDs ESPN/SofaScore. H1 continua em validação; sem promoção automática."])
    return "\n".join(lines)
