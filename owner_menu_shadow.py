"""Private OWNER Telegram keyboard and read-only views of frozen R3/R4 data.
No supplier requests, model changes, snapshots or actual betting actions.
"""
from collections import defaultdict,Counter
from contextlib import closing
from datetime import datetime
from pathlib import Path
from math import isfinite

from fonte_api_football_shadow import TZ
from api_football_recovery_auto_shadow import _connect,_outcome
from api_football_r3_coverage import PANEL_CAP
from api_football_painel_shadow import _ro
from api_football_recovery_odds_shadow import describe,SEND_AGE,MAX_AGE

BUTTONS=(
    ("📋 Análises de hoje","⭐ Top 5 do modelo"),
    ("💎 VALUE experimental","💬 Estado das odds"),
    ("📊 Resultados","📈 Desempenho"),
    ("🌍 Campeonatos","🧠 Modelo H1"),
    ("🧪 Banca virtual","🛠 Estado do sistema"),
    ("🧠 Consenso R3/W1","📐 Comparação R3/W1"),
    ("🎚 Calibração RC1",),
    ("🏠 Menu principal",),
)
ACTIONS={
    "📋 Análises de hoje":"today",
    "⭐ Top 5 do modelo":"top",
    "💎 VALUE experimental":"value",
    "💬 Estado das odds":"odds",
    "📊 Resultados":"results",
    "📈 Desempenho":"performance",
    "🌍 Campeonatos":"leagues",
    "🧠 Modelo H1":"h1",
    "🧪 Banca virtual":"paper",
    "🧠 Consenso R3/W1":"consensus",
    "📐 Comparação R3/W1":"comparison",
    "🎚 Calibração RC1":"calibration",
    "🛠 Estado do sistema":"system",
    "🏠 Menu principal":"menu",
}
COMMANDS={
    "/r3_hoje":"today","/r3_top5":"top","/r3_value":"value",
    "/r3_resultados":"results","/r3_performance":"performance",
    "/r3_ligas":"leagues","/r3_banca":"paper","/r3_consenso":"consensus","/r3_comparacao":"comparison","/r3_calibracao":"calibration","/menu":"menu",
}

def keyboard():
    return {"keyboard":[[{"text":t} for t in row] for row in BUTTONS],
            "resize_keyboard":True,"is_persistent":True,"one_time_keyboard":False,
            "input_field_placeholder":"Escolhe uma opção"}

def intro():
    return ("⚽ PAINEL PESSOAL — OWNER\n"
            "Escolhe uma opção no teclado abaixo.\n"
            "🔬 R3/R4 experimentais, separados das previsões oficiais.\n"
            "As consultas do painel são locais; não forçam novas odds ou apostas.")

def _rows(path,day=None):
    if not Path(path).is_file():return []
    with closing(_connect(path)) as db:
        if day is not None:
            return [dict(r) for r in db.execute("SELECT * FROM predictions WHERE day=? ORDER BY ko,rank",(day,))]
        return [dict(r) for r in db.execute("SELECT * FROM predictions ORDER BY day DESC,ko DESC,rank")]

def _quotes(path,day):
    if not Path(path).is_file():return {}
    with closing(_ro(path)) as db:
        return {r["id"]:dict(r) for r in db.execute("SELECT * FROM quotes WHERE day=?",(day,))}

def _state(r,now):
    if r["state"]=="void":return "Anulado"
    if r["state"]=="settled":
        return ("✅" if _outcome(r["market"],r["gh"],r["ga"]) else "❌")+f" FT {r['gh']}–{r['ga']}"
    if r["ko"]<=now.timestamp():return "Aguarda resultado"
    return "Enviada" if r["sent"] else "Por enviar"

def _usable(q,r,now):
    if not q or q["state"]!="observada" or r["state"]!="pending" or r["ko"]<=now.timestamp():return False
    return (all(type(q.get(k)) in (int,float) and isfinite(q[k]) for k in ("observed","changed","price"))
            and q["price"]>1 and 0<=now.timestamp()-q["observed"]<=SEND_AGE
            and 0<=now.timestamp()-q["changed"]<=MAX_AGE)

def _line(r,now):
    return (f"#{r['rank']} • {datetime.fromtimestamp(r['ko'],TZ):%H:%M} {r['name']}\n"
            f"{r['league']} | {r['market']} | estimativa {r['prob']:.1%}\n"
            f"{_state(r,now)}")

def render(root,action,now=None):
    now=(now or datetime.now(TZ)).astimezone(TZ)
    root=Path(root);day=now.date().isoformat()
    r3=root/"af_r3_recovery_shadow.sqlite3";r4=root/"af_r4_quotes_shadow.sqlite3"
    if action=="calibration":
        from api_football_r3_calibration_shadow import DB_NAME,report
        return report(r3,root/DB_NAME,now)
    if action=="comparison":
        from api_football_r3_comparison_shadow import report
        return report(r3,now)
    if action=="consensus":
        from api_football_consensus_shadow import report
        return report(r3,now)
    if action in {"today","top","value"}:
        rows=_rows(r3,day)
        title={"today":"📋 ANÁLISES DE HOJE","top":"⭐ TOP 5 DO MODELO","value":"💎 VALUE TEÓRICO EXPERIMENTAL"}[action]
        lines=[f"{title} — {day}",f"R3: {len(rows)}/{max(PANEL_CAP,len(rows))} congeladas | {sum(r['sent'] for r in rows)} enviadas"]
        if action=="top":
            rows=sorted((r for r in rows if r["state"]=="pending" and r["ko"]>now.timestamp()),key=lambda r:r["rank"])[:5]
            lines.append("Ranking congelado R3; não ranking de rentabilidade.")
        if action=="value":
            quotes=_quotes(r4,day)
            rows=[r for r in rows if _usable(quotes.get(r["id"]),r,now) and r["prob"]*quotes[r["id"]]["price"]-1>=.05]
            lines.append("Só jogos futuros com observação R4 dentro dos limites atuais e margem estimada ≥5%.")
        comparisons={}
        if action in {"today","top"}:
            from api_football_weighted_view import details
            comparisons=details(r3,day)
        for r in rows:
            lines.append(_line(r,now))
            if r["id"] in comparisons:lines.append(comparisons[r["id"]])
            if action in {"today","top"}:
                try:
                    from api_football_native_reference_shadow import DB_NAME,describe as reference_detail
                    ref=reference_detail(root/DB_NAME,r,now)
                    if ref:lines.append(ref)
                except Exception:
                    pass  # A separate reference must never break the prediction view.
            if action=="value":
                detail=describe(r4,r,now)
                if detail:lines.append(detail)
        if not rows:lines.append("Sem análises elegíveis nesta consulta.")
        lines.append("🔒 Experimental; sem indicação de aposta. Zero novas consultas de odds.")
        return "\n\n".join(lines)
    rows=_rows(r3)
    if action=="results":
        final=[r for r in rows if r["state"] in {"settled","void"}]
        lines=["📊 RESULTADOS R3 — EXPERIMENTAL",f"Total {len(rows)} | resultados/anulações {len(final)} | pendentes {sum(r['state']=='pending' for r in rows)}"]
        for r in final[:20]:lines.append(r["day"]+" | "+_line(r,now))
        if not final:lines.append("Ainda sem resultados confirmados.")
        return "\n\n".join(lines+["Últimos 20 resultados; sem ROI ou apostas reais."])
    if action in {"performance","leagues"}:
        field="market" if action=="performance" else "league"
        groups=defaultdict(Counter)
        for r in rows:
            c=groups[r[field]]
            c["total"]+=1
            if r["state"]=="settled":c["wins" if _outcome(r["market"],r["gh"],r["ga"]) else "losses"]+=1
            else:c[r["state"]]+=1
        lines=["📈 DESEMPENHO POR MERCADO" if action=="performance" else "🌍 CAMPEONATOS R3"]
        for k,c in sorted(groups.items(),key=lambda x:(-x[1]["total"],x[0]))[:50]:
            n=c["wins"]+c["losses"]
            rate=f"{c['wins']/n:.0%}" if n else "n/a"
            lines.append(f"• {k}: {c['total']} registos | {c['wins']}✅ {c['losses']}❌ | acerto {rate} ({n} liquidados) | pendentes {c['pending']} | anulados {c['void']}")
        if not groups:lines.append("Ainda sem registos.")
        if action=="performance":
            from api_football_weighted_view import report
            lines.append(report(r3))
        return "\n".join(lines+["🔒 Amostra experimental; taxa de acerto não demonstra vantagem financeira. Sem ROI/CLV."])
    raise ValueError("unknown view")
