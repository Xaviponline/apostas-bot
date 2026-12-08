"""XG1 manual sample audit: coverage only, no forecast, write or odds."""
from collections import Counter
from datetime import datetime
from math import isfinite
from time import monotonic
import os
import re
import requests

from fonte_api_football_shadow import TZ, _config, _pedir, _inteiro
from api_football_motor_shadow import _fixture, _fulltime, RESERVE

# Fixed sample, including second tiers; not selected by xG availability.
LEAGUES = (39, 40, 140, 135, 94, 78)
SEASON = 2026
PER_LEAGUE = 3
MAX_CALLS = len(LEAGUES) + 1
MAX_SECONDS = 90


def _complete(raw):
    if not isinstance(raw, dict):
        return None
    response = raw.get("response")
    paging = raw.get("paging")
    if (not isinstance(response, list) or not isinstance(paging, dict)
            or _inteiro(paging.get("current")) != 1
            or _inteiro(paging.get("total")) != 1
            or _inteiro(raw.get("results")) != len(response)):
        return None
    return response


def _number(value):
    if isinstance(value, str):
        if not re.fullmatch(r"[0-9]+(?:\.[0-9]+)?", value.strip()):
            return None
        value = float(value)
    if type(value) not in (int, float) or not isfinite(value) or not 0 <= value <= 20:
        return None
    return float(value)


def extract_xg(raw, expected, now):
    """Match exact AF fixture/team/league/season/time and FT score, both teams."""
    match = _fulltime(_fixture(raw), now)
    keys = ("event_id", "liga_codigo", "season", "timestamp",
            "casa_id", "fora_id", "golos_casa", "golos_fora")
    if match is None or any(match[k] != expected[k] for k in keys):
        return "identidade/FT divergente", None
    stats = raw.get("statistics")
    if not isinstance(stats, list) or not stats:
        return "sem estatísticas", None
    teams = {}
    for entry in stats:
        if not isinstance(entry, dict) or not isinstance(entry.get("team"), dict):
            return "estatísticas inválidas", None
        tid = _inteiro(entry["team"].get("id"))
        if tid not in (match["casa_id"], match["fora_id"]) or tid in teams:
            return "equipas ambíguas", None
        fields = entry.get("statistics")
        if not isinstance(fields, list):
            return "estatísticas inválidas", None
        candidates = [s.get("value") for s in fields if isinstance(s, dict)
                      and s.get("type") == "expected_goals"]
        if len(candidates) > 1:
            return "xG duplicado", None
        if not candidates or candidates[0] is None:
            teams[tid] = None
        else:
            val = _number(candidates[0])
            if val is None:
                return "xG inválido", None
            teams[tid] = val
    if len(teams) != 2 or any(v is None for v in teams.values()):
        return "xG incompleto", None
    return "xG bilateral", (teams[match["casa_id"]], teams[match["fora_id"]])


def audit(now=None, session=None):
    now = (now or datetime.now(TZ)).astimezone(TZ)
    lines = ["🔬 XG1 — COBERTURA xG | OWNER SHADOW",
             "Amostra fixa: 6 ligas, época 2026, até 3 FT recentes por liga.",
             "Sem previsão, odds, gravação ou novos modelos."]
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
        return "\n".join(lines + ["Quota/conta não verificadas ou insuficientes. Zero pedidos de fixtures."])
    deadline = monotonic() + MAX_SECONDS
    expected = {}
    failures = {}
    counts = Counter()
    calls = 0
    for league in LEAGUES:
        if monotonic() >= deadline:
            failures[league] = "limite de tempo"
            continue
        calls += 1
        raw, err = _pedir(session, "/fixtures", key, {"league": league, "season": SEASON})
        rows = _complete(raw)
        if err or rows is None:
            failures[league] = "histórico indisponível/incompleto"
            continue
        matches = {}
        duplicate = set()
        for row in rows:
            m = _fulltime(_fixture(row), now)
            if (m is None or m["liga_codigo"] != league or m["season"] != SEASON
                    or m["timestamp"] > now.timestamp()-86400):
                continue
            mid = m["event_id"]
            if mid in matches:
                duplicate.add(mid)
            matches[mid] = m
        sample = sorted((m for mid,m in matches.items() if mid not in duplicate),
                        key=lambda m: (-m["timestamp"], m["event_id"]))[:PER_LEAGUE]
        for m in sample:
            mid = m["event_id"]
            if mid in expected:
                failures[league] = "ID repetido entre ligas"
                return "\n".join(lines + [f"Identidade ambígua; {calls} pedidos, sem pedido de detalhes."])
            expected[mid] = m
    if not expected or monotonic() >= deadline:
        return "\n".join(lines + [f"Sem lote elegível no limite de tempo; {calls}/{MAX_CALLS} pedidos."])
    calls += 1
    raw, err = _pedir(session, "/fixtures", key, {"ids": "-".join(map(str, sorted(expected)))})
    rows = _complete(raw)
    if err or rows is None:
        return "\n".join(lines + [f"Lote ids indisponível/incompleto; {calls}/{MAX_CALLS} pedidos. Sem fallback automático."])
    detail = {}
    duplicate = set()
    for row in rows:
        m = _fixture(row)
        if m is None:
            continue
        mid = m["event_id"]
        if mid in detail:
            duplicate.add(mid)
        detail[mid] = row
    if set(detail)-set(expected):
        return "\n".join(lines + [f"Lote contém IDs não pedidos; {calls}/{MAX_CALLS} pedidos. Sem inferir cobertura."])
    for league in LEAGUES:
        selected = [m for m in expected.values() if m["liga_codigo"] == league]
        statuses = Counter()
        for m in selected:
            mid = m["event_id"]
            if mid in duplicate:
                state = "ID duplicado"
            elif mid not in detail:
                state = "jogo omitido"
            else:
                state, _ = extract_xg(detail[mid], m, now)
            statuses[state] += 1
            counts[state] += 1
        extra = " | "+failures[league] if league in failures else ""
        lines.append(f"Liga {league}: {statuses['xG bilateral']}/{len(selected)} xG bilateral, alvo {PER_LEAGUE}"+extra)
        if statuses:
            lines.append("  "+", ".join(f"{k}: {v}" for k,v in sorted(statuses.items())))
    lines.append(f"TOTAL: {counts['xG bilateral']}/{len(expected)} jogos com xG bilateral; alvo 18.")
    lines.append(f"Quota: {calls}/{MAX_CALLS} pedidos lógicos fixtures; reserva inicial {RESERVE}.")
    lines.append("Amostra pequena e retrospectiva. Não prova cobertura integral, disponibilidade histórica pré-jogo ou melhoria do modelo.")
    return "\n".join(lines)
