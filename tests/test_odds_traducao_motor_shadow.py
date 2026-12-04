import tempfile
import sqlite3
import unittest
from contextlib import closing
from datetime import timedelta
from pathlib import Path
from unittest.mock import Mock,patch

from odds_traducao_motor_shadow import _predictions,_pairs,compare,run
from api_football_market_diag_shadow import cache_schema,store_cache,parse
from test_api_football_betano_alargado_shadow import game,payload
from test_api_football_market_diag_shadow import football
from test_api_football_mapa_shadow import NOW
from main_competicoes import BotPremiumDiarioCompeticoes

def pred():
    a,j,i=game()
    p=dict(j,data_jogo=(NOW+timedelta(days=1)).date().isoformat(),
           modelo_versao="V1.2",ranking_modelo=1,estado="pendente",
           timestamp_jogo=j["timestamp"],mercado="Under 2.5 Golos")
    return p,i

class C1Tests(unittest.TestCase):
    def test_same_payload_and_no_assumed_baseline(self):
        p,i=pred();data=payload(i,NOW.isoformat());cat=parse([football()])[0]
        self.assertEqual(compare(data,p,i,NOW,{},cat),
                         ("mercado_nao_disponivel","recente","ativo recente",True))
        self.assertEqual(compare(data,p,i,NOW,None,cat)[0],"baseline desconhecida")
        self.assertEqual(compare(data,p,i,NOW,cat,cat)[:2],("recente","recente"))
        self.assertFalse(compare(payload(i),p,i,NOW,{},cat)[3])
        self.assertIsNone(compare(dict(data,fixtureId="wrong"),p,i,NOW,{},cat)[1])

    def test_snapshot_and_catalogue_uniqueness(self):
        p,i=pred();day=(NOW+timedelta(days=1)).date()
        self.assertEqual(len(_predictions([p],day,NOW)[0]),1)
        self.assertFalse(_predictions([p,p],day,NOW)[0])
        self.assertFalse(_predictions([dict(p,estado="liquidado")],day,NOW)[0])
        self.assertEqual(len(_pairs([p],[i],day,NOW)[0]),1)
        self.assertFalse(_pairs([p],[i,{"fixtureId":i["fixtureId"]}],day,NOW)[0])
        self.assertFalse(_pairs([p,dict(p,ranking_modelo=2)],[i],day,NOW)[0])

    def test_round_and_cache_read_only(self):
        p,i=pred();cat=parse([football()])[0]
        with tempfile.TemporaryDirectory() as tmp:
            cache=Path(tmp)/"b2.sqlite3";path=Path(tmp)/"c1.sqlite3"
            with closing(sqlite3.connect(cache)) as db:
                cache_schema(db);store_cache(db,NOW,cat)
            before=cache.read_bytes()
            odds=Mock(provider="oddspapi",configurada=True,papi_bookmaker="betano.pt",contexto_operacao=None,_catalogo_mercados={})
            odds._get_papi.side_effect=[[i],payload(i,NOW.isoformat())]
            args=(path,cache,[p],odds,lambda *a:True,lambda:False)
            out=run(*args,agora=NOW,clock=lambda:NOW)
            self.assertIn("Ganhos de frescura/extração 1",out)
            self.assertIn("B2 estrita recente (7 mercados suportados): 1",out)
            self.assertNotIn("1.95",out)
            self.assertEqual(cache.read_bytes(),before)
            self.assertEqual(odds._catalogo_mercados,{})
            self.assertIn("zero pedidos novos",run(*args,agora=NOW,clock=lambda:NOW))
            self.assertEqual(odds._get_papi.call_count,2)

    def test_unknown_legacy_simulated_without_mutation(self):
        p,i=pred();cat=parse([football()])[0]
        with tempfile.TemporaryDirectory() as tmp:
            cache=Path(tmp)/"b2.sqlite3";path=Path(tmp)/"c1.sqlite3"
            with closing(sqlite3.connect(cache)) as db:
                cache_schema(db);store_cache(db,NOW,cat)
            odds=Mock(provider="oddspapi",configurada=True,papi_bookmaker="betano.pt",contexto_operacao=None,_catalogo_mercados=None)
            odds._get_papi.side_effect=[[i],[],payload(i,NOW.isoformat())]
            out=run(path,cache,[p],odds,lambda *a:True,lambda:False,agora=NOW,clock=lambda:NOW)
            self.assertIn("Baseline simulada",out)
            self.assertIn("Ganhos de frescura/extração 1",out)
            self.assertIsNone(odds._catalogo_mercados)
            self.assertEqual(odds._get_papi.call_args_list[1].args,("/markets",{"language":"en"}))

    def test_no_cache_no_http_and_priority(self):
        p,i=pred()
        with tempfile.TemporaryDirectory() as tmp:
            cache=Path(tmp)/"b2.sqlite3";path=Path(tmp)/"c1.sqlite3"
            odds=Mock(provider="oddspapi",configurada=True,papi_bookmaker="betano.pt",_catalogo_mercados={})
            args=(path,cache,[p],odds,lambda *a:True,lambda:True)
            self.assertIn("Cache B2 ausente",run(*args,agora=NOW))
            with closing(sqlite3.connect(cache)) as db:
                cache_schema(db);store_cache(db,NOW,parse([football()])[0])
            self.assertIn("CLV prioritário",run(*args,agora=NOW))
            odds._get_papi.assert_not_called()

    def test_owner_only_and_invalid_argument(self):
        b=BotPremiumDiarioCompeticoes.__new__(BotPremiumDiarioCompeticoes)
        b.username=None
        b.enviar_mensagem=Mock()
        b._e_owner_admin=Mock(side_effect=lambda cid,uid: cid==45 and uid==45)
        b.processar_comando(45,"/odds_traducao_motor_shadow",user_id=44)
        b.enviar_mensagem.assert_not_called()
        b.processar_comando(45,"/odds_traducao_motor_shadow invalid",user_id=45)
        self.assertIn("Formato:",b.enviar_mensagem.call_args.args[1])
