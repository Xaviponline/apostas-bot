import sqlite3
import tempfile
import unittest
from contextlib import closing
from datetime import timedelta
from pathlib import Path
from unittest.mock import Mock,patch

from api_football_market_diag_shadow import parse,shape,cache_schema,store_cache,load_cache,report_category
from api_football_betano_alargado_shadow import executar_b1,_inspect
from api_football_mapa_shadow import _safe_pairs
from test_api_football_betano_alargado_shadow import game,market,payload
from test_api_football_mapa_shadow import NOW
from collections import Counter

def football():
    return dict(market(),sportId=10,playerProp=False)

class B2Tests(unittest.TestCase):
    def test_parser_documented_and_envelope(self):
        m=football()
        for raw in ([m],{"markets":[m]}):
            out,form,c=parse(raw)
            self.assertEqual(len(out),1)
            self.assertEqual(out["1"]["outcomes"]["1"],"Under")
            self.assertEqual(c["football"],1)
        self.assertFalse(parse([dict(m,sportId=11)])[0])
        self.assertFalse(parse([market()])[0])
        self.assertFalse(parse([m,dict(m,marketName="Other")])[0])
        self.assertFalse(parse([m,dict(m,outcomes=None)])[0])
        self.assertFalse(parse([dict(m,playerProp=None)])[0])
        self.assertFalse(parse({"markets":[m],"error":"secret text"})[0])
        self.assertFalse(parse({"markets":[m],"data":[m]})[0])
        self.assertNotIn("secret",shape({"secret_key":"secret value","error":"secret text"}))

    def test_cache_preserved_and_expires(self):
        with closing(sqlite3.connect(":memory:")) as db:
            cache_schema(db)
            cat=parse([football()])[0]
            store_cache(db,NOW,cat)
            store_cache(db,NOW+timedelta(hours=1),{})
            self.assertEqual(load_cache(db,NOW+timedelta(hours=2)),(cat,7200))
            self.assertEqual(load_cache(db,NOW+timedelta(hours=25))[0],{})
            self.assertEqual(load_cache(db,NOW-timedelta(seconds=1))[0],{})

    def test_category_not_claimed_as_country(self):
        a,j,i=game()
        i["categoryName"]="England"
        rows,_=_safe_pairs([j],[i],NOW,(NOW+timedelta(days=1)).date(),Counter({1:1}))
        self.assertIn("igual ao país AF 1",report_category([j],[i],rows))
        self.assertEqual(rows[0][18],1) # explicit country field already present
        i.pop("tournamentCountryName",None)
        i.pop("countryName",None)
        rows,_=_safe_pairs([j],[i],NOW,(NOW+timedelta(days=1)).date(),Counter({1:1}))
        self.assertIn("igual ao país AF 1",report_category([j],[i],rows))
        self.assertEqual(rows[0][18],0) # category evidence not silently promoted

    def test_missing_bookmaker_fields(self):
        _,j,i=game()
        for fields,expected in [
            ({"hasOdds":False},"sem flag de odds e sem campo bookmakerOdds"),
            ({"hasOdds":True},"campo bookmakerOdds ausente"),
            ({"bookmakerOdds":None},"bookmakerOdds nulo"),
            ({"bookmakerOdds":[]},"bookmakerOdds tipo inesperado"),
            ({"bookmakerOdds":{}},"Betano ausente")]:
            data=dict(i,**fields)
            self.assertEqual(_inspect(data,j,i,NOW,{},diagnostic=True)[0],expected)

    def test_b2_live_path_and_old_b1_report_preserved(self):
        a,j,i=game()
        i["categoryName"]="England"
        odds=Mock(provider="oddspapi",configurada=True,papi_bookmaker="betano.pt",contexto_operacao=None)
        odds._get_papi.side_effect=[[i],[football()],payload(i,NOW.isoformat())]
        status={"response":{"subscription":{"active":True,"plan":"pro"},"requests":{"current":1,"limit_day":7500}}}
        with tempfile.TemporaryDirectory() as tmp,patch.dict("os.environ",{"API_FOOTBALL_KEY":"never_echo"}),patch(
            "api_football_identidade_shadow._pedir",side_effect=[(status,None),({"response":[a]},None)]) as af:
            path=Path(tmp)/"b1.sqlite3"
            with closing(sqlite3.connect(path)) as db:
                with db:
                    db.execute("CREATE TABLE b1_runs(day TEXT PRIMARY KEY,report TEXT)")
                    db.execute("INSERT INTO b1_runs VALUES(?,?)",(NOW.date().isoformat(),"OLD B1"))
            out=executar_b1(path,odds,lambda *a:True,NOW,Mock(),clock=lambda:NOW,b2=True)
            self.assertIn("BETANO B2 SHADOW",out)
            self.assertIn("Linhas 1 | futebol 1",out)
            self.assertIn("Under 2.5 Golos: 1 / 1 / 0",out)
            self.assertNotIn("1.95",out)
            self.assertNotIn("never_echo",out)
            self.assertEqual(odds._get_papi.call_args_list[1].args,("/markets",{"language":"en","sportId":10}))
            self.assertIn("zero novos pedidos",executar_b1(path,odds,lambda *a:True,NOW,Mock(),b2=True))
            self.assertEqual(af.call_count,2)
            self.assertEqual(odds._get_papi.call_count,3)
            with closing(sqlite3.connect(path)) as db:
                self.assertEqual(db.execute("SELECT report FROM b1_runs").fetchone()[0],"OLD B1")
                self.assertEqual(len(load_cache(db,NOW)[0]),1)
