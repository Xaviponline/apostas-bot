"""Scoped candidate aliases based on the manually reviewed gap report.
No global aliases, no fuzzy matching, no confirmed identity or persistence.
"""
from collections import Counter, defaultdict
from datetime import datetime
from fonte_api_football_shadow import TZ
from odds_identidade_guard import _normalizar,verificar_hora_fixture
from api_football_identidade_shadow import (
    comparar_catalogos,_par_controlado,_contexto_incompativel,categoria,ORDEM,
)

# AF competition, expected country, OP tournament labels, canonical name pairs.
# Hypotheses from the OWNER report, never approval of IDs.
REGRAS={
    79:("Germany",("2 Bundesliga","2. Bundesliga","Bundesliga 2"),(
        ("SpVgg Greuther Fürth","Greuther Furth"),
        ("1. FC Nürnberg","1 FC Nuremberg"),)),
    40:("England",("Championship","EFL Championship"),(
        ("Swansea","Swansea City"),("Derby","Derby County"),)),
    141:("Spain",("Segunda Division","La Liga 2","LaLiga 2","LaLiga Hypermotion"),(
        ("Deportivo La Coruna","RC Deportivo de A Coruna"),)),
    203:("Turkey",("Super Lig","Süper Lig"),(
        ("Amed","Amed Sportif Faaliyetler"),)),
}
# Candidate competition IDs observed in the report; no use to establish
# identity or accept a one-to-many league mapping (e.g. AF 111).
LIGAS_OBSERVADAS={931:"26056",58:"1131",59:"1111",60:"26058",454:"26048"}

def _chave(j):
    return j["event_ref"]

def _fid(i):
    return str(i.get("fixtureId") or "").strip()

def _pares_contexto(j,i):
    regra=REGRAS.get(j.get("liga_codigo"))
    if regra is None or categoria(j) not in {"ESPN candidata","outras sénior/indeterminadas"}:
        return False
    pais,ligas,aliases=regra
    if _normalizar(j.get("pais"))!=_normalizar(pais):
        return False
    if _normalizar(i.get("tournamentName")) not in {_normalizar(x) for x in ligas}:
        return False
    if _contexto_incompativel(j,i):
        return False
    a=_par_controlado(j.get("casa"),j.get("fora"))
    b=_par_controlado(i.get("participant1Name"),i.get("participant2Name"))
    if a is None or b is None or a[2:]!=b[2:]:
        return False
    from odds_auditoria import AuditoriaOdds
    canon=AuditoriaOdds._canon_equipa
    equivalencias={(canon(x),canon(y)) for x,y in aliases}
    dif=[k for k in (0,1) if a[k]!=b[k]]
    # Exactly one scoped alias plus exact canonical other side.
    return len(dif)==1 and (a[dif[0]],b[dif[0]]) in equivalencias

def auditar_contexto(jogos,fixtures,now,alvo):
    base=[]
    comparar_catalogos(jogos,fixtures,now,alvo,controlado=True,pares=base)
    usados={_fid(i) for j,i in base}
    resolvidos={_chave(j) for j,i in base}
    indice=defaultdict(list)
    ids=Counter()
    for i in fixtures:
        if not isinstance(i,dict) or not _fid(i):
            continue
        try:
            dt=datetime.fromisoformat(str(i.get("startTime") or "").replace("Z","+00:00"))
            if dt.utcoffset() is None or dt<=now or dt.astimezone(TZ).date()!=alvo:
                continue
        except (ValueError,TypeError,OverflowError):
            continue
        ids[_fid(i)]+=1
        indice[_normalizar(i.get("tournamentName"))].append(i)
    propostas=[]
    rejeitados=Counter()
    for j in jogos:
        if _chave(j) in resolvidos or j.get("liga_codigo") not in REGRAS:
            continue
        labels={_normalizar(x) for x in REGRAS[j["liga_codigo"]][1]}
        cand=[i for label in labels for i in indice[label]
              if _pares_contexto(j,i) and verificar_hora_fixture(j["timestamp"],i.get("startTime"),True)[0]]
        if not cand:
            continue
        if len(cand)!=1 or ids[_fid(cand[0])]!=1 or _fid(cand[0]) in usados:
            rejeitados["ambíguo/ID usado"]+=1
            continue
        propostas.append((j,cand[0]))
    usos=Counter(_fid(i) for _,i in propostas)
    novos=[]
    for j,i in propostas:
        if usos[_fid(i)]!=1:
            rejeitados["ID disputado"]+=1
        else:
            novos.append((j,i))
    ligas=Counter((j["liga_codigo"],str(i.get("tournamentId") or "")) for j,i in base)
    linhas=[f"📆 {alvo} | AF {len(jogos)} | OddsPapi {len(fixtures)}",
            f"🔗 Base controlada: {len(base)} | novos candidatos contextuais: {len(novos)} | total: {len(base)+len(novos)}",
            f"🚫 Ambiguidade/ID em conflito: {sum(rejeitados.values())}",
            f"🏆 Regras de equipa: {sum(len(x[2]) for x in REGRAS.values())} em {len(REGRAS)} ligas; nenhuma global.",
            "📌 Novas hipóteses (não identidades aprovadas):"]
    for j,i in novos[:6]:
        linhas.append(f"• {j['casa'][:30]} / {j['fora'][:30]} ↔ {str(i.get('participant1Name') or '')[:30]} / {str(i.get('participant2Name') or '')[:30]}")
    linhas.append("🏆 IDs de ligas observados (apenas apoio / outras variantes):")
    for lid,oid in LIGAS_OBSERVADAS.items():
        outros=sum(n for (a,b),n in ligas.items() if a==lid and b!=oid)
        linhas.append(f"• AF {lid} ↔ OP {oid}: {ligas[lid,oid]} / {outros}")
    linhas.extend(["⚠️ Liga FAW 111 não é mapeada para uma única divisão.",
                   "⚠️ Hipóteses limitadas ao contexto observado; sem odds, gravação ou mudanças oficiais."])
    return linhas
