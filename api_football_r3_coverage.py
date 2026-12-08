"""R3-only domestic senior expansion; H1 universe and history remain frozen.
Names below are candidate allowlists, not assumed API league IDs. Each new
league-season must be verified by the provider's current League metadata.
"""
from collections import Counter,defaultdict
from odds_identidade_guard import _normalizar
from fonte_api_football_shadow import _inteiro
from api_football_identidade_shadow import categoria

VERSION="R3-E1"
PANEL_CAP=12
EXTRA_CAP=12
MIN_FT=40
MIN_TEAM_FT=8
SENIOR={"ESPN candidata","outras sénior/indeterminadas"}
CANDIDATES={
    "Portugal":("Liga 3",),
    "Germany":("3. Liga",),
    "Italy":("Serie C - Girone A","Serie C - Girone B","Serie C - Girone C"),
    "France":("National 1","National"),
    "Belgium":("Challenger Pro League","First Division B"),
    "Turkey":("1. Lig",),
    "Scotland":("League One","League Two"),
    "Austria":("2. Liga",),
    "Denmark":("1st Division",),
    "Greece":("Super League 2",),
    "Switzerland":("Challenge League",),
    "Sweden":("Superettan",),
    "Norway":("1. Division",),
    "Poland":("Ekstraklasa","I Liga"),
    "Czech-Republic":("Czech Liga","First League"),
    "Romania":("Liga I","Liga II"),
    "Croatia":("HNL","First NL"),
    "Serbia":("Super Liga",),
    "Hungary":("NB I",),
    "Slovakia":("Super Liga",),
    "Slovenia":("1. SNL",),
    "Finland":("Veikkausliiga",),
    "Ukraine":("Premier League",),
    "Saudi-Arabia":("Pro League","Division 1"),
    "Japan":("J1 League","J2 League"),
    "South-Korea":("K League 1","K League 2"),
    "Australia":("A-League",),
    "Mexico":("Liga MX",),
    "Colombia":("Primera A",),
    "Chile":("Primera Division",),
    "Uruguay":("Primera Division",),
}
ALLOWED={(_normalizar(c),_normalizar(n)) for c,names in CANDIDATES.items() for n in names}

def eligible_name(j):
    return ((_normalizar(j.get("pais")),_normalizar(j.get("liga"))) in ALLOWED
            and categoria(j) in SENIOR)

def verified_keys(raw,groups):
    """Reject duplicate league IDs and paginated/incomplete metadata."""
    if not isinstance(raw,dict):return set()
    rows=raw.get("response");paging=raw.get("paging")
    if not isinstance(rows,list) or len(rows)>3500:return set()
    if not isinstance(paging,dict) or paging.get("current")!=1 or paging.get("total")!=1:return set()
    ids=Counter()
    for row in rows:
        league=row.get("league") if isinstance(row,dict) else None
        if isinstance(league,dict):ids[_inteiro(league.get("id"))]+=1
    out=set()
    for row in rows:
        if not isinstance(row,dict):continue
        league,country,seasons=row.get("league"),row.get("country"),row.get("seasons")
        if not isinstance(league,dict) or not isinstance(country,dict) or not isinstance(seasons,list):continue
        lid=_inteiro(league.get("id"))
        if lid is None or ids[lid]!=1 or league.get("type")!="League":continue
        names=(_normalizar(country.get("name")),_normalizar(league.get("name")))
        if names not in ALLOWED:continue
        years=Counter(_inteiro(s.get("year")) for s in seasons if isinstance(s,dict))
        for season in seasons:
            if not isinstance(season,dict) or season.get("current") is not True:continue
            year=_inteiro(season.get("year"));key=(lid,year)
            js=groups.get(key,())
            if years[year]!=1 or not js:continue
            if all(eligible_name(j) and (_normalizar(j["pais"]),_normalizar(j["liga"]))==names for j in js):
                out.add(key)
    return out

def supported(j,hist):
    if len(hist)<MIN_FT:return False
    return all(sum(t in (p["casa_id"],p["fora_id"]) for p in hist)>=MIN_TEAM_FT
               for t in (j["casa_id"],j["fora_id"]))
