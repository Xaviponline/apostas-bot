"""AV1 manual pre-kickoff availability audit of frozen R3 fixtures.
No model adjustment, persistence, provider retries, odds or financial actions.
"""
from collections import Counter
from contextlib import closing
from datetime import datetime
from pathlib import Path
from time import monotonic
import os
import requests

from fonte_api_football_shadow import TZ, _config, _pedir, _inteiro
from api_football_motor_shadow import _fixture, RESERVE
from api_football_recovery_auto_shadow import _connect
from api_football_xg_coverage_shadow import _complete

MAX_FIXTURES = 6
MAX_CALLS = MAX_FIXTURES + 2
MAX_SECONDS = 90
MIN_LEAD = 15 * 60
MAX_LEAD = 150 * 60


def _coverage(raw, league, season):
    rows = _complete(raw)
    if rows is None or len(rows) != 1 or not isinstance(rows[0], dict):
        return None, None
    row = rows[0]
    meta = row.get("league")
    seasons = row.get("seasons")
    if (not isinstance(meta, dict) or _inteiro(meta.get("id")) != league
            or not isinstance(seasons, list)):
        return None, None
    matching = [s for s in seasons if isinstance(s, dict)
                and _inteiro(s.get("year")) == season]
    if len(matching) != 1 or not isinstance(matching[0].get("coverage"), dict):
        return None, None
    coverage = matching[0]["coverage"]
    fixtures = coverage.get("fixtures")
    lineup = fixtures.get("lineups") if isinstance(fixtures, dict) else None
    injury = coverage.get("injuries")
    return (lineup if type(lineup) is bool else None,
            injury if type(injury) is bool else None)


def _identity(raw, row, observed):
    f = _fixture(raw)
    return (f is not None and f["status"] == "NS"
            and f["event_id"] == row["id"] and f["liga_codigo"] == row["liga"]
            and f["season"] == row["season"] and f["casa_id"] == row["home"]
            and f["fora_id"] == row["away"] and f["timestamp"] == row["ko"]
            and observed < row["ko"])


def _lineup(raw, row):
    lineups = raw.get("lineups")
    if not isinstance(lineups, list) or not lineups:
        return "não observados"
    teams, players = set(), set()
    for entry in lineups:
        if not isinstance(entry, dict) or not isinstance(entry.get("team"), dict):
            return "inválidos"
        tid = _inteiro(entry["team"].get("id"))
        if tid not in (row["home"], row["away"]) or tid in teams:
            return "inválidos"
        teams.add(tid)
        eleven = entry.get("startXI")
        if not isinstance(eleven, list) or len(eleven) != 11:
            return "incompletos"
        for item in eleven:
            p = item.get("player") if isinstance(item, dict) else None
            pid = _inteiro(p.get("id")) if isinstance(p, dict) else None
            if pid is None or pid <= 0 or pid in players:
                return "inválidos"
            players.add(pid)
    return "dois XI observados" if len(teams) == 2 else "incompletos"


def _injuries(rows, row, observed):
    """Empty records are not proof that no player is unavailable."""
    if observed >= row["ko"]:
        return "consulta tardia"
    counts = Counter()
    seen = set()
    for item in rows:
        if not isinstance(item, dict):
            return "resposta inválida"
        f, team, player, league = (item.get(k) for k in ("fixture","team","player","league"))
        if not isinstance(f, dict) or _inteiro(f.get("id")) is None:
            return "resposta inválida"
        if _inteiro(f.get("id")) != row["id"]:
            continue
        if not all(isinstance(z, dict) for z in (team, player, league)):
            return "identidade incompleta"
        tid, pid = _inteiro(team.get("id")), _inteiro(player.get("id"))
        if (tid not in (row["home"], row["away"]) or pid is None or pid <= 0
                or _inteiro(league.get("id")) != row["liga"]
                or _inteiro(league.get("season")) != row["season"]):
            return "identidade divergente"
        ts = _inteiro(f.get("timestamp"))
        if ts != row["ko"]:
            return "horário divergente"
        kind = player.get("type")
        if kind not in ("Missing Fixture", "Questionable"):
            kind = "outro"
        if pid in seen:
            return "registos duplicados"
        seen.add(pid)
        counts[kind] += 1
    if not counts:
        return "sem registos devolvidos (não prova zero ausências)"
    return (f"ausências indicadas {counts['Missing Fixture']}; "
            f"em dúvida {counts['Questionable']}; outros {counts['outro']}")


def audit(path, now=None, session=None, clock=None):
    clock = clock or (lambda: datetime.now(TZ))
    now = (now or clock()).astimezone(TZ)
    lines = ["🔬 AV1 — LESÕES E ESCALAÇÕES | OWNER SHADOW",
             "Observação pré-jogo, até 6 R3 futuras (T-150 a T-15). Sem ajuste do modelo."]
    if path is None or not Path(path).is_file():
        return "\n".join(lines + ["Sem base R3. Zero pedidos."])
    with closing(_connect(path)) as db:
        rows = [dict(r) for r in db.execute(
            """SELECT * FROM predictions WHERE day=? AND state='pending'
               AND captured<ko AND captured<=? AND ko>=? AND ko<=?
               ORDER BY ko,rank,id LIMIT ?""",
            (now.date().isoformat(), now.timestamp(), now.timestamp()+MIN_LEAD,
             now.timestamp()+MAX_LEAD, MAX_FIXTURES))]
    if not rows:
        return "\n".join(lines + ["Sem R3 na janela. Zero pedidos."])
    key = _config(os.environ.get("API_FOOTBALL_KEY"))
    if key is None:
        return "\n".join(lines + ["Sem credencial configurada."])
    session = session or requests.Session()
    status, err = _pedir(session, "/status", key)
    data = status.get("response") if isinstance(status, dict) else None
    sub = data.get("subscription") if isinstance(data, dict) else None
    quota = data.get("requests") if isinstance(data, dict) else None
    used = _inteiro(quota.get("current")) if isinstance(quota, dict) else None
    cap = _inteiro(quota.get("limit_day")) if isinstance(quota, dict) else None
    if (err or not isinstance(sub, dict) or sub.get("active") is not True
            or used is None or cap is None or cap-used < MAX_CALLS+RESERVE):
        return "\n".join(lines + ["Quota/conta não verificadas ou insuficientes. Zero pedidos de dados."])
    deadline = monotonic()+MAX_SECONDS
    calls = 0
    coverage = {}
    for pair in sorted({(r["liga"],r["season"]) for r in rows}):
        if monotonic() >= deadline:
            break
        calls += 1
        raw, err = _pedir(session,"/leagues",key,{"id":pair[0],"season":pair[1]})
        coverage[pair] = (None,None) if err else _coverage(raw,*pair)
    active = [r for r in rows if r["ko"] > clock().timestamp()]
    detail = {}
    duplicate = set()
    detail_ok = False
    if active and monotonic() < deadline:
        calls += 1
        raw, err = _pedir(session,"/fixtures",key,{"ids":"-".join(str(r["id"]) for r in active)})
        observed = clock().timestamp()
        values = _complete(raw)
        if not err and values is not None:
            detail_ok = True
            requested = {r["id"] for r in active}
            for item in values:
                f = _fixture(item)
                if f is None or f["event_id"] not in requested:
                    detail_ok = False
                    break
                if f["event_id"] in detail:
                    duplicate.add(f["event_id"])
                detail[f["event_id"]] = item
    verified = [r for r in active if detail_ok and r["id"] in detail and r["id"] not in duplicate
                and _identity(detail[r["id"]],r,observed)]
    injury_targets = [r for r in verified if coverage.get((r["liga"],r["season"]),(None,None))[1] is True
                      and r["ko"] > clock().timestamp()]
    injuries = None
    injury_observed = None
    if injury_targets and monotonic() < deadline:
        calls += 1
        raw, err = _pedir(session,"/injuries",key,{"ids":"-".join(str(r["id"]) for r in injury_targets)})
        injury_observed = clock().timestamp()
        values = _complete(raw)
        ids = {r["id"] for r in injury_targets}
        if (not err and values is not None and all(isinstance(x,dict)
                and isinstance(x.get("fixture"),dict)
                and _inteiro(x["fixture"].get("id")) in ids for x in values)):
            injuries = values
    valid_ids = {r["id"] for r in verified}
    target_ids = {r["id"] for r in injury_targets}
    n_xi = 0
    def flag(v):
        return "sim" if v is True else "não" if v is False else "?"
    for r in rows:
        lc, ic = coverage.get((r["liga"],r["season"]),(None,None))
        lines.append(f"• {str(r['name'])[:60]} | AF {r['id']} | {datetime.fromtimestamp(r['ko'],TZ):%H:%M}")
        if r["id"] not in valid_ids:
            lines.append("  Identidade/estado pré-jogo não confirmados; sem interpretação.")
            continue
        xi = _lineup(detail[r["id"]],r)
        n_xi += xi == "dois XI observados"
        lead = (r["ko"]-observed)/60
        lines.append(f"  XI ({flag(lc)} cobertura declarada): {xi} em T-{lead:.0f} min.")
        absence = (_injuries(injuries,r,injury_observed) if injuries is not None and r["id"] in target_ids
                   else "não verificado")
        lines.append(f"  Ausências ({flag(ic)} cobertura declarada): {absence}.")
    lines.append(f"XI bilaterais: {n_xi}/{len(verified)} verificados; amostra inicial {len(rows)}.")
    lines.append(f"Pedidos lógicos de dados: {calls}/{MAX_CALLS}; reserva inicial {RESERVE}.")
    lines.append("Observação pontual, não prova disponibilidade histórica, qualidade ou efeito preditivo.")
    return "\n".join(lines)
