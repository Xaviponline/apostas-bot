import tempfile
import unittest
from collections import Counter
from datetime import datetime,timedelta
from pathlib import Path
from unittest.mock import patch

from fonte_api_football_shadow import TZ
from api_football_motor_shadow import _fixture
from api_football_betano_alargado_shadow import _catalog,_sample
from api_football_r4_equivalences import pairs,names_match
from api_football_recovery_odds_shadow import _quote
from test_api_football_mapa_shadow import raw,op
from test_api_football_betano_alargado_shadow import market,payload

NOW=datetime(2026,12,7,9,5,tzinfo=TZ)
BASE=NOW-timedelta(hours=17)
DAY=NOW.date()
CAT=_catalog([market()])
RULE_CASES=[
    (128,"Argentina","Liga Profesional Argentina","Primera LPF","Rosario Central","Boca Juniors","Rosario Central","Boca Juniors"),
    (140,"Spain","La Liga","LaLiga","Sevilla","Malaga","Sevilla","Malaga"),
    (141,"Spain","Segunda División","LaLiga 2","Burgos","Cadiz","Burgos","Cadiz"),
    (89,"Netherlands","Eerste Divisie","Eerste Divisie","Dordrecht","Vitesse","FC Dordrecht","Vitesse Arnhem"),
    (94,"Portugal","Primeira Liga","Liga Portugal","Alverca","Moreirense","FC Alverca SAD","Moreirense FC"),
    (135,"Italy","Serie A","Serie A","Venezia","Sassuolo","Venezia FC","Sassuolo Calcio"),
    (179,"Scotland","Premiership","Premiership","Hibernian","Rangers","Hibernian FC","Glasgow Rangers"),
]
def game(case,n=1):
    lid,country,af,opp,h,a,oh,oa=case
    r=raw(n,BASE)
    r["league"].update(id=lid,name=af,country=country)
    r["teams"]["home"].update(id=n*2,name=h)
    r["teams"]["away"].update(id=n*2+1,name=a)
    j=_fixture(r)
    i=op(n,BASE,tid=lid,hid=f"h{n}",aid=f"a{n}")
    i.update(tournamentName=opp,tournamentCountryName=country,participant1Name=oh,participant2Name=oa)
    return j,i

class ScopedEquivalencesTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.m1=Path(self.temp.name)/"m1"

    def resolve(self,js,items,ids=None,history=()):
        with patch("api_football_r4_equivalences._history",return_value=history):
            return pairs(js,items,NOW,DAY,ids if ids is not None else Counter(j["event_id"] for j in js),self.m1)

    def test_scoped_report_cases_and_quote(self):
        for case in RULE_CASES:
            with self.subTest(case=case):
                j,i=game(case)
                self.assertEqual(self.resolve([j],[i]),{j["event_id"]:(j,i)})
                self.assertEqual(_quote(payload(i,NOW.isoformat()),j,i,"Under 2.5 Golos",CAT,NOW)[0],"observada")
        j,i=game(RULE_CASES[2])
        self.assertFalse(self.resolve([j],[dict(i,tournamentName="LaLiga")]))
        j,i=game(RULE_CASES[4])
        self.assertFalse(self.resolve([dict(j,pais="Spain")],[i]))
        self.assertFalse(self.resolve([j],[dict(i,participant2Name="Moreirense FC B")]))
        self.assertFalse(self.resolve([j],[dict(i,participant1Name="FC Alverca SAD U19")]))

    def test_global_ambiguity_and_ids(self):
        j,i=game(RULE_CASES[3])
        self.assertFalse(self.resolve([j],[i,dict(i,fixtureId="second")]))
        self.assertFalse(self.resolve([j],[i,{"fixtureId":i["fixtureId"]}]))
        self.assertFalse(self.resolve([j],[i],Counter({1:2})))
        self.assertFalse(self.resolve([j],[dict(i,participant2Id=i["participant1Id"])]))
        self.assertFalse(self.resolve([j],[dict(i,startTime=(NOW+timedelta(hours=2,minutes=6)).isoformat())]))
        other=dict(i,fixtureId="other",participant1Name=j["casa"],participant2Name=j["fora"])
        self.assertFalse(self.resolve([j],[i,other]))
        another=dict(j,event_id=2,event_ref="af-2")
        self.assertFalse(self.resolve([j,another],[i]))

    def test_m1_veto_and_no_history_fallback(self):
        j,i=game(RULE_CASES[3])
        # Without readable M1, do not add scoped links.
        self.assertFalse(self.resolve([j],[i],history=None))
        conflicting={"af":str(j["event_id"]),"op":"different","af_liga":j["liga_codigo"],"op_liga":str(i["tournamentId"])}
        self.assertFalse(self.resolve([j],[i],history=[conflicting]))
        # Original B2 stays available on missing M1.
        orig=dict(i,participant1Name=j["casa"],participant2Name=j["fora"])
        self.assertEqual(self.resolve([j],[orig],history=None),{1:(j,orig)})

    def test_payload_names_context_and_market_remain_strict(self):
        j,i=game(RULE_CASES[4])
        data=payload(i,NOW.isoformat())
        self.assertTrue(names_match(j,i,data))
        self.assertIsNone(_quote(dict(data,participant1Name="Alverca"),j,i,"Under 2.5 Golos",CAT,NOW)[1])
        self.assertIsNone(_quote(dict(data,tournamentName="Liga Portugal 2"),j,i,"Under 2.5 Golos",CAT,NOW)[1])
        self.assertIsNone(_quote(dict(data,participant1Id="wrong"),j,i,"Under 2.5 Golos",CAT,NOW)[1])
        self.assertIsNone(_quote(data,j,i,"Under 3.5 Golos",CAT,NOW)[1])
        self.assertIsNone(_quote(payload(i,(NOW-timedelta(minutes=61)).isoformat()),j,i,"Under 2.5 Golos",CAT,NOW)[1])

    def test_past_league_evidence_only_with_exact_current_names(self):
        j,i=game((136,"Italy","Serie B","Italian Serie B","Home Alpha","Away Beta","Home Alpha","Away Beta"))
        from api_football_identidade_shadow import categoria
        past=[]
        for n in range(6):
            past.append({"af":str(100+n),"op":"past-"+str(n),
                "day":(NOW.date()-timedelta(days=1+n//2)).isoformat(),
                "af_liga":136,"op_liga":str(i["tournamentId"]),
                "category":categoria(j),"exact":1,
                "af_home":1000+n*2,"af_away":1001+n*2,
                "op_home":"old-h"+str(n),"op_away":"old-a"+str(n)})
        self.assertEqual(self.resolve([j],[i],history=past),{1:(j,i)})
        self.assertFalse(self.resolve([j],[i],history=past[:5]))
        self.assertFalse(self.resolve([j],[dict(i,participant2Name="Other Beta")],history=past))
        self.assertFalse(self.resolve([j],[i,dict(i,fixtureId="second")],history=past))
        self.assertFalse(self.resolve([j],[i],history=past+[dict(past[0],af="777",op="conflict",op_liga="other")]))
        self.assertFalse(self.resolve([j],[i],history=[dict(r,day=NOW.date().isoformat()) for r in past]))
