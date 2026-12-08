import unittest
import tempfile
from pathlib import Path
from contextlib import closing
from datetime import timedelta
from unittest.mock import patch,Mock
from api_football_r3_coverage import verified_keys,eligible_name,supported,PANEL_CAP,VERSION
from api_football_motor_shadow import _fixture
from api_football_same_day_shadow import report
from api_football_recovery_auto_shadow import _connect,_freeze
from test_api_football_same_day_shadow import fixture,NOW,STATUS

def extra(i=1,**kwargs):
    r=fixture(i,lid=999,**kwargs)
    r["league"].update(name="Liga 3",country="Portugal")
    return r

META={"paging":{"current":1,"total":1},"response":[{
    "league":{"id":999,"name":"Liga 3","type":"League"},
    "country":{"name":"Portugal"},"seasons":[{"year":2026,"current":True}]}]}

class CoverageTests(unittest.TestCase):
    def test_exact_metadata_and_no_duplicate_or_cup(self):
        j=_fixture(extra())
        groups={(999,2026):[j]}
        self.assertTrue(eligible_name(j))
        self.assertEqual(verified_keys(META,groups),{(999,2026)})
        self.assertFalse(verified_keys(dict(META,paging={"current":1,"total":2}),groups))
        self.assertFalse(verified_keys(dict(META,response=META["response"]*2),groups))
        row=META["response"][0]
        self.assertFalse(verified_keys(dict(META,response=[dict(row,league=dict(row["league"],type="Cup"))]),groups))
        self.assertFalse(verified_keys(dict(META,response=[dict(row,seasons=[{"year":2025,"current":True}])]),groups))
        self.assertFalse(eligible_name(dict(j,liga="Liga 3 U19")))
        self.assertFalse(eligible_name(dict(j,pais="Spain")))
        self.assertFalse(supported(j,[{"casa_id":1,"fora_id":2}]*39))

    def test_capture_expansion_and_preserved_priority(self):
        past=[extra(100+i,ko=NOW-timedelta(days=i+1),status="FT",gh=2,ga=1,
                    home=1 if i%2 else 2,away=2 if i%2 else 1) for i in range(45)]
        capture=Mock(side_effect=lambda day,top,now:len(top))
        with patch.dict("os.environ",{"API_FOOTBALL_KEY":"never_echo"}),patch(
            "api_football_same_day_shadow._pedir",side_effect=[
                (STATUS,None),({"response":[extra()]},None),(META,None),({"response":past},None)
            ]) as call,patch("api_football_same_day_shadow.AnalisadorInteligente._melhor_selecao",
                            return_value={"mercado":"Under 3.5 Golos","probabilidade":.7,"score":70,"probabilidade_bruta":.7}),patch(
            "api_football_same_day_shadow.weighted_predict",return_value={"version":"W1","probabilities":{"Under 3.5 Golos":.7}}):
            out=report(NOW,Mock(),clock=lambda:NOW,capture=capture)
        self.assertIn("Expansão E1: 1",out)
        self.assertIn("capacidade de painel 1/12",out)
        self.assertEqual(call.call_args_list[2].args[1],"/leagues")
        self.assertEqual(capture.call_args.args[1][0][0]["expanded_league"],VERSION)

    def test_hard_cap_and_no_untagged_expanded_snapshot(self):
        with tempfile.TemporaryDirectory() as d,closing(_connect(Path(d)/"r3",True)) as db:
            with db:db.execute("INSERT INTO runs VALUES(?,9,'running')",(NOW.date().isoformat(),))
            picks=[({"mercado":"Under 3.5 Golos","probabilidade":.7},_fixture(fixture(i))) for i in range(1,21)]
            self.assertEqual(_freeze(db,NOW.date(),picks,NOW,9,lambda:NOW),PANEL_CAP)
            self.assertEqual(db.execute("SELECT COUNT(*) FROM predictions").fetchone()[0],PANEL_CAP)
            self.assertEqual(_freeze(db,NOW.date(),[(picks[0][0],_fixture(extra(100)))],NOW,9,lambda:NOW),0)
