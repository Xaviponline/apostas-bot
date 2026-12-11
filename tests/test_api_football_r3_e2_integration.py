import tempfile
import unittest
from contextlib import closing
from datetime import datetime,timedelta
from pathlib import Path
from unittest.mock import Mock,patch

from fonte_api_football_shadow import TZ
from api_football_r3_coverage import E2_START,E2_VERSION,VERSION,policy_for,verified_keys
from api_football_motor_shadow import _fixture
from api_football_same_day_shadow import report
from api_football_recovery_auto_shadow import _connect,_freeze
from test_api_football_same_day_shadow import fixture,STATUS

NOW=datetime(2026,12,12,9,tzinfo=TZ)

def row(i,lid=187,season=2026,country="Algeria",name="Ligue 2",**kwargs):
    r=fixture(i,lid=lid,season=season,**kwargs)
    r["league"].update(country=country,name=name)
    return r

def payload(rows):
    return {"response":rows,"results":len(rows),"paging":{"current":1,"total":1}}

def meta(lid=187,season=2026,country="Algeria",name="Ligue 2"):
    return {"league":{"id":lid,"name":name,"type":"League"},"country":{"name":country},
            "seasons":[{"year":season,"current":True}]}

def history(factory):
    return payload([factory(i+1000,ko=NOW-timedelta(days=i+1),status="FT",gh=2,ga=1,
                       home=1 if i%2 else 2,away=2 if i%2 else 1) for i in range(45)])

PICK={"mercado":"Under 3.5 Golos","probabilidade":.7,"score":70,"probabilidade_bruta":.7}
W1={"version":"W1","probabilities":{"Under 3.5 Golos":.7},"lh":1.4,"la":1.1,
    "n":45,"weight":32.,"home_weight":16.,"away_weight":16.}

class E2IntegrationTests(unittest.TestCase):
    def test_exact_audited_seasons_and_prospective_start(self):
        j=_fixture(row(1))
        self.assertEqual(policy_for(j,E2_START),E2_VERSION)
        self.assertIsNone(policy_for(j,E2_START-timedelta(days=1)))
        self.assertIsNone(policy_for(dict(j,season=2027),E2_START))
        self.assertIsNone(policy_for(dict(j,liga_codigo=999),E2_START))
        self.assertIsNone(policy_for(dict(j,pais="Egypt"),E2_START))
        self.assertIsNone(policy_for(dict(j,liga="Ligue 2 U19"),E2_START))
        self.assertEqual(policy_for(_fixture(row(2,lid=887,country="Egypt",name="Second League")),E2_START),E2_VERSION)
        groups={(187,2026):[j]}
        raw=payload([meta()])
        self.assertEqual(verified_keys(raw,groups,E2_START),{(187,2026)})
        self.assertFalse(verified_keys(payload([meta(),meta()]),groups,E2_START))
        self.assertFalse(verified_keys(dict(raw,results=2),groups,E2_START))
        self.assertFalse(verified_keys(raw,groups,E2_START-timedelta(days=1)))
        self.assertFalse(verified_keys(payload([meta(country="Egypt")]),groups,E2_START))

    def test_existing_priority_and_same_quota_with_e2(self):
        original=lambda i,**kw:fixture(i,lid=39,**kw)
        e1=lambda i,**kw:row(i,lid=999,country="Portugal",name="Liga 3",**kw)
        e2=lambda i,**kw:row(i,**kw)
        future=[original(1,ko=NOW+timedelta(hours=3)),
                e1(2,ko=NOW+timedelta(hours=3)),
                e2(3,ko=NOW+timedelta(hours=3))]
        metadata=payload([meta(),meta(lid=999,country="Portugal",name="Liga 3")])
        capture=Mock(side_effect=lambda day,top,now:len(top))
        with patch.dict("os.environ",{"API_FOOTBALL_KEY":"never_echo"}),patch(
            "api_football_same_day_shadow._pedir",side_effect=[
                (STATUS,None),(payload(future),None),(metadata,None),
                (history(original),None),(history(e1),None),(history(e2),None)
            ]) as api,patch("api_football_same_day_shadow.AnalisadorInteligente._melhor_selecao",return_value=PICK):
            out=report(NOW,Mock(),clock=lambda:NOW,capture=capture)
        self.assertIn("E2: 1 no painel",out)
        self.assertIn("/fixtures 4/31",out)
        self.assertEqual(api.call_count,6)
        top=capture.call_args.args[1]
        self.assertEqual([j["event_id"] for _,j in top],[1,2,3])
        self.assertEqual([s.get("expanded_league") for s,_ in top],[None,VERSION,E2_VERSION])

    def test_e2_history_rejected_if_incomplete(self):
        capture=Mock(return_value=0)
        h=history(row);h["paging"]["total"]=2
        with patch.dict("os.environ",{"API_FOOTBALL_KEY":"never_echo"}),patch(
            "api_football_same_day_shadow._pedir",side_effect=[
                (STATUS,None),(payload([row(3,ko=NOW+timedelta(hours=3))]),None),
                (payload([meta()]),None),(h,None)]):
            out=report(NOW,Mock(),clock=lambda:NOW,capture=capture)
        self.assertIn("E2 histórico incompleto",out)
        self.assertEqual(capture.call_args.args[1],[])

    def test_freeze_explicit_tag_and_no_backfill(self):
        j=_fixture(row(1,ko=NOW+timedelta(hours=3)))
        with tempfile.TemporaryDirectory() as d,closing(_connect(Path(d)/"r3",True)) as db:
            day=NOW.date()
            with db:db.execute("INSERT INTO runs VALUES(?,9,'running')",(day.isoformat(),))
            wrong=dict(PICK,expanded_league=VERSION,weighted_candidate=W1)
            correct=dict(PICK,expanded_league=E2_VERSION,weighted_candidate=W1)
            self.assertEqual(_freeze(db,day,[(wrong,j)],NOW,9,lambda:NOW),0)
            self.assertEqual(_freeze(db,day,[(correct,j)],NOW,9,lambda:NOW),1)
            self.assertEqual(db.execute("SELECT policy FROM coverage_r3 WHERE id=1").fetchone()[0],E2_VERSION)
            self.assertEqual(db.execute("SELECT COUNT(*) FROM weighted_w1").fetchone()[0],1)
            before=NOW-timedelta(days=1)
            old=_fixture(row(2,ko=before+timedelta(hours=3)))
            self.assertEqual(_freeze(db,before.date(),[(correct,old)],before,9,lambda:before),0)
