import tempfile
import unittest
from collections import Counter
from datetime import timedelta
from pathlib import Path
from unittest.mock import Mock,patch

from api_football_betano_alargado_shadow import (
    CAP,_sample,_catalog,_inspect,auditar,executar_b1)
from api_football_motor_shadow import _fixture
from main_competicoes import BotPremiumDiarioCompeticoes
from test_api_football_mapa_shadow import NOW,raw,op

def game(n=1,lid=39,flag=True):
    af=raw(n)
    af["league"]["id"]=lid
    af["league"]["name"]=f"League {lid}"
    af["teams"]["home"]={"id":n*2,"name":f"Home {n}"}
    af["teams"]["away"]={"id":n*2+1,"name":f"Away {n}"}
    j=_fixture(af)
    i=op(n,tid=lid)
    i["participant1Name"]=j["casa"]
    i["participant2Name"]=j["fora"]
    i["tournamentName"]=j["liga"]
    if flag is not None:i["hasOdds"]=flag
    return af,j,i

def market():
    return {"marketId":1,"marketName":"Total Goals","period":"Full Time","handicap":2.5,
            "outcomes":[{"outcomeId":1,"outcomeName":"Under"},{"outcomeId":2,"outcomeName":"Over"}]}

def payload(i,ts=None):
    p={"active":True,"price":1.95}
    if ts is not None:p["bookmakerChangedAt"]=ts
    return dict(i,bookmakerOdds={"betano.pt":{"bookmakerIsActive":True,"markets":{
        "1":{"marketActive":True,"outcomes":{"1":{"players":{"0":p}}}}}}})

class B1Tests(unittest.TestCase):
    def test_strata_and_cap(self):
        items=[game(n,n+100,(True,False,None)[n%3]) for n in range(1,25)]
        j=[x[1] for x in items];i=[x[2] for x in items]
        selected,eligible,base,rej,blocked=_sample(j,i,NOW,(NOW+timedelta(days=1)).date(),Counter({x["event_id"]:1 for x in j}))
        self.assertEqual(len(selected),CAP)
        self.assertEqual(len(eligible),24)
        self.assertEqual(len({x["liga_codigo"] for x,_ in selected}),CAP)
        self.assertEqual(Counter(x.get("hasOdds") for _,x in selected),{True:4,False:4,None:4})

    def test_conflicts_and_duplicates_rejected(self):
        _,j,i=game()
        _,j2,i2=game(2,39,False)
        i2["tournamentId"]=88
        day=(NOW+timedelta(days=1)).date()
        self.assertFalse(_sample([j,j2],[i,i2],NOW,day,Counter({1:1,2:1}))[0])
        self.assertFalse(_sample([j],[i,{"fixtureId":i["fixtureId"]}],NOW,day,Counter({1:1}))[0])
        self.assertFalse(_sample([j],[i],NOW,day,Counter({1:2}))[0])

    def test_actual_market_freshness_and_no_inference(self):
        _,j,i=game()
        cat=_catalog([market()])
        data=payload(i,NOW.isoformat())
        state,counts,families,active,fresh,amb=_inspect(data,j,i,NOW,cat)
        self.assertEqual(state,"ativo recente")
        self.assertEqual(active,{"Under 2.5 Golos"})
        self.assertEqual(fresh,active)
        self.assertEqual(counts["recentes"],1)
        self.assertEqual(_inspect(data,j,i,NOW,{})[3],set())
        self.assertEqual(_inspect(payload(i),j,i,NOW,cat)[0],"ativo sem frescura comprovada")
        self.assertEqual(_inspect(payload(i,(NOW-timedelta(hours=7)).isoformat()),j,i,NOW,cat)[1]["odd_desatualizada"],1)
        self.assertEqual(_inspect(payload(i,(NOW+timedelta(hours=1)).isoformat()),j,i,NOW,cat)[1]["odd_data_futura"],1)
        self.assertFalse(_inspect(data,j,i,NOW,_catalog([dict(market(),period="")]))[3])
        self.assertFalse(_inspect(data,j,i,NOW,_catalog([dict(market(),handicap=None)]))[3])
        self.assertFalse(_catalog([market(),market()]))

    def test_identity_state_and_ambiguity(self):
        _,j,i=game();cat=_catalog([market()]);data=payload(i,NOW.isoformat())
        self.assertEqual(_inspect(dict(data,fixtureId="wrong"),j,i,NOW,cat)[0],"ID/payload não comprovado")
        self.assertEqual(_inspect(dict(data,participant1Id="wrong"),j,i,NOW,cat)[0],"IDs de contexto incompatíveis")
        book=data["bookmakerOdds"]["betano.pt"]
        players=book["markets"]["1"]["outcomes"]["1"]["players"]
        players["extra"]=dict(players["0"])
        self.assertEqual(_inspect(data,j,i,NOW,cat)[5],{"Under 2.5 Golos"})
        self.assertFalse(_inspect(data,j,i,NOW,cat)[3])
        book["suspended"]=True
        self.assertEqual(_inspect(data,j,i,NOW,cat)[0],"Betano suspensa")

    def test_bounded_round_and_persisted_cache(self):
        a,j,i=game()
        odds=Mock(provider="oddspapi",configurada=True,papi_bookmaker="betano.pt",contexto_operacao=None)
        odds._get_papi.side_effect=[[i],[market()],payload(i,NOW.isoformat())]
        status={"response":{"subscription":{"active":True,"plan":"pro"},"requests":{"current":1,"limit_day":7500}}}
        with tempfile.TemporaryDirectory() as tmp,patch.dict("os.environ",{"API_FOOTBALL_KEY":"never_echo"}),patch(
            "api_football_identidade_shadow._pedir",side_effect=[(status,None),({"response":[a]},None)]) as af:
            path=Path(tmp)/"b1.sqlite3"
            out=executar_b1(path,odds,lambda *a:True,NOW,Mock(),clock=lambda:NOW)
            self.assertIn("Eventos ativos recentes 1",out)
            self.assertIn("Under 2.5 Golos: 1 / 1 / 0",out)
            self.assertNotIn("1.95",out)
            self.assertNotIn("never_echo",out)
            again=executar_b1(path,odds,lambda *a:True,NOW,Mock(),clock=lambda:NOW)
            self.assertIn("zero novos pedidos",again)
            self.assertEqual(af.call_count,2)
            self.assertEqual([x.args[0] for x in odds._get_papi.call_args_list],["/fixtures","/markets","/odds"])

    def test_quota_and_time_stop_before_prices(self):
        _,j,i=game()
        odds=Mock(papi_bookmaker="betano.pt",contexto_operacao=None)
        odds._get_papi.return_value=[market()]
        args=([j],[i],NOW,(NOW+timedelta(days=1)).date(),Counter({1:1}),odds)
        out="\n".join(auditar(*args,lambda *a:False,clock=lambda:NOW))
        self.assertIn("reserva",out.lower())
        odds._get_papi.assert_not_called()
        out="\n".join(auditar(*args,lambda *a:True,clock=lambda:NOW,mono=Mock(side_effect=[0,0,0,46])))
        self.assertIn("/odds tentados 0/1",out)
        odds._get_papi.assert_called_once()

    def test_owner_only_and_clv_priority(self):
        b=BotPremiumDiarioCompeticoes.__new__(BotPremiumDiarioCompeticoes)
        b.username=None
        b.enviar_mensagem=Mock()
        b._e_owner_admin=Mock(side_effect=lambda cid,uid: cid==45 and uid==45)
        b._af_shadow_ocupado=Mock(return_value=False)
        b.previsoes=Mock(path="/tmp/official.json")
        b._selecoes_clv_proximas=Mock(return_value=[{}])
        with patch("api_football_betano_alargado_shadow.executar_b1") as run:
            b.processar_comando(45,"/api_football_betano_alargado",user_id=44)
            b.enviar_mensagem.assert_not_called()
            b.processar_comando(45,"/api_football_betano_alargado",user_id=45)
            self.assertIn("CLV oficial prioritário",b.enviar_mensagem.call_args.args[1])
            run.assert_not_called()
