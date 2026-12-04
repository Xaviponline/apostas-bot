"""Independent AF classification and catalogue identity: no price requests."""
import os
import unittest
from datetime import datetime, timedelta, timezone
from unittest.mock import Mock, patch
from collections import Counter

from api_football_identidade_shadow import (
    categoria, chave_prioridade, comparar_catalogos, relatorio_identidade_shadow,
    ESPN_CANDIDATAS,
)
from main_competicoes import BotPremiumDiarioCompeticoes

NOW=datetime(2026,12,4,10,tzinfo=timezone.utc)
DAY=(NOW+timedelta(days=1)).date()
KO=datetime(2026,12,5,15,tzinfo=timezone.utc)

def af(lid=39,liga="Premier League",casa="Home United",fora="Away FC",ts=KO):
    return {"liga_codigo":lid,"liga":liga,"casa":casa,"fora":fora,"timestamp":ts.timestamp()}

def op(fid="x",casa="Home United",fora="Away FC",ts=KO,liga="Premier League"):
    return {"fixtureId":fid,"participant1Name":casa,"participant2Name":fora,
            "startTime":ts.isoformat(),"tournamentName":liga,"hasOdds":True}

def response(d):
    m=Mock(status_code=200)
    m.json.return_value=d
    return m

class IdentityAuditTests(unittest.TestCase):
    def test_candidate_map_and_classes(self):
        self.assertEqual(len(ESPN_CANDIDATAS),34)
        self.assertEqual(categoria(af()),"ESPN candidata")
        self.assertEqual(categoria(af(488,"U19 Bundesliga")),"formação/reservas")
        self.assertEqual(categoria(af(706,"Campionato Primavera - 2")),"formação/reservas")
        self.assertEqual(categoria(af(39,"Premier League",casa="Home United B")),"formação/reservas")
        self.assertEqual(categoria(af(123,"Women's League")),"feminino")
        self.assertEqual(categoria(af(123,"Club Friendlies")),"amigáveis")
        self.assertEqual(categoria(af(123,"Unknown League")),"outras sénior/indeterminadas")
        self.assertLess(chave_prioridade((39,2026),[af()]),
                        chave_prioridade((488,2026),[af(488,"U19 Bundesliga")]*20))

    def test_exact_names_order_and_time(self):
        c,g,p,e=comparar_catalogos([af(casa="Hôme United")],[op()],NOW,DAY)
        self.assertEqual(c["candidato único"],1)
        self.assertEqual(c["nome de liga igual"],1)
        self.assertEqual(c["hasOdds genérico"],1)
        self.assertEqual(p["ESPN candidata"],1)
        c,*_=comparar_catalogos([af()],[op(casa="Away FC",fora="Home United")],NOW,DAY)
        self.assertEqual(c["nomes sem par exato"],1)
        c,*_=comparar_catalogos([af()],[op(ts=KO+timedelta(minutes=31))],NOW,DAY)
        self.assertEqual(c["hora incompatível"],1)

    def test_no_fuzzy_no_ambiguity_no_shared_id(self):
        c,*_=comparar_catalogos([af()],[op(casa="Home United U19")],NOW,DAY)
        self.assertEqual(c["candidato único"],0)
        c,*_=comparar_catalogos([af()],[op(),op("y")],NOW,DAY)
        self.assertEqual(c["ambíguo"],1)
        c,*_=comparar_catalogos([af(),af()],[op()],NOW,DAY)
        self.assertEqual(c["ambíguo"],2)
        c,*_=comparar_catalogos([af()],[op(),op(casa="Other Home")],NOW,DAY)
        self.assertEqual(c["ambíguo"],1)

    def test_no_betano_claim_from_generic_flag(self):
        c,*_=comparar_catalogos([af()],[op(liga="Other tournament")],NOW,DAY)
        self.assertEqual(c["candidato único"],1)
        self.assertEqual(c["nome de liga igual"],0)

    def test_quota_block_no_calls(self):
        odds=Mock(provider="oddspapi",configurada=True)
        s=Mock()
        out=relatorio_identidade_shadow(odds,lambda *a:False,NOW,s)
        self.assertIn("Reserva de quota/CLV",out)
        odds._get_papi.assert_not_called()
        s.get.assert_not_called()

    def test_catalogue_only_one_request_each(self):
        odds=Mock(provider="oddspapi",configurada=True)
        odds.contexto_operacao=None
        odds._get_papi.return_value=[op()]
        s=Mock()
        s.get.side_effect=[
            response({"response":{"subscription":{"active":True},"requests":{"current":1,"limit_day":7500}}}),
            response({"response":[{
                "fixture":{"id":99,"status":{"short":"NS"},"date":KO.isoformat()},
                "league":{"id":39,"season":2026,"name":"Premier League"},
                "teams":{"home":{"id":1,"name":"Home United"},"away":{"id":2,"name":"Away FC"}},
            }]}),
        ]
        with patch.dict(os.environ,{"API_FOOTBALL_KEY":"never_echo"}):
            out=relatorio_identidade_shadow(odds,lambda *a:True,NOW,s)
        self.assertIn("Candidatos únicos",out)
        self.assertIn("1/1",out)
        self.assertIn("não comprova disponibilidade Betano PT",out)
        self.assertNotIn("never_echo",out)
        self.assertEqual(s.get.call_count,2)
        odds._get_papi.assert_called_once()
        self.assertEqual(odds._get_papi.call_args.args[0],"/fixtures")

    def test_controlled_aliases_and_no_subset_matching(self):
        j=af(casa="Athletic Club",fora="Away FC")
        i=op(casa="Athletic Bilbao",fora="Away")
        pairs=[]
        c,*_=comparar_catalogos([j],[i],NOW,DAY)
        self.assertEqual(c["candidato único"],0)
        c,*_=comparar_catalogos([j],[i],NOW,DAY,controlado=True,pares=pairs)
        self.assertEqual(c["candidato único"],1)
        self.assertEqual(pairs,[(j,i)])
        c,*_=comparar_catalogos([j],[op(casa="Athletic Bilbao City",fora="Away")],NOW,DAY,controlado=True)
        self.assertEqual(c["candidato único"],0)
        c,*_=comparar_catalogos([j],[i,op("y",casa="Athletic Bilbao FC",fora="Away")],NOW,DAY,controlado=True)
        self.assertEqual(c["ambíguo"],1)

    def test_controlled_context_rejects_country_and_category(self):
        j=af()
        j["pais"]="England"
        i=op()
        i["countryName"]="Scotland"
        c,*_=comparar_catalogos([j],[i],NOW,DAY,controlado=True)
        self.assertEqual(c["contexto incompatível"],1)
        c,*_=comparar_catalogos([j],[op(liga="Women's League")],NOW,DAY,controlado=True)
        self.assertEqual(c["contexto incompatível"],1)
        c,*_=comparar_catalogos([j],[op(casa="Home United U19")],NOW,DAY,controlado=True)
        self.assertEqual(c["candidato único"],0)

    def test_crosswalk_historical_eligibility_and_no_price_request(self):
        from api_football_identidade_shadow import _relatorio_cruzamento
        j=af(casa="Athletic Club",fora="Away FC")
        j.update({"event_ref":"af:v3:fixture:99","season":2026})
        i=op(casa="Athletic Bilbao",fora="Away")
        s=Mock()
        s.get.return_value=response({"response":[]})
        with patch("api_football_motor_shadow._analise",return_value={"qualidade":100}):
            out="\n".join(_relatorio_cruzamento([j],[i],NOW,DAY,s,"secret",21))
        self.assertIn("Exatos originais: 0 | normalização controlada: 1",out)
        self.assertIn("Candidatos com amostra apta: 1",out)
        self.assertIn("hasOdds genérico: 1",out)
        self.assertNotIn("secret",out)
        self.assertEqual(s.get.call_count,1)
        self.assertEqual(s.get.call_args.kwargs["params"],{"league":39,"season":2026})
        s.reset_mock()
        out="\n".join(_relatorio_cruzamento([j],[i],NOW,DAY,s,"secret",20))
        self.assertIn("Quota AF insuficiente",out)
        s.get.assert_not_called()

    def test_crosswalk_unknown_history_not_counted_as_insufficient(self):
        from api_football_identidade_shadow import _relatorio_cruzamento
        j=af()
        j.update({"event_ref":"af:v3:fixture:99","season":2026})
        s=Mock()
        s.get.return_value=Mock(status_code=429)
        out="\n".join(_relatorio_cruzamento([j],[op()],NOW,DAY,s,"secret",21))
        self.assertIn("Amostra insuficiente: 0 | histórico desconhecido/fora: 1",out)

    def test_owner_only(self):
        bot=BotPremiumDiarioCompeticoes.__new__(BotPremiumDiarioCompeticoes)
        bot.username=None
        bot.enviar_mensagem=Mock()
        bot.odds=Mock()
        bot._quota_permite_captura=Mock()
        bot._e_owner_admin=Mock(side_effect=lambda cid,uid: cid==45 and uid==45)
        with patch("api_football_identidade_shadow.relatorio_identidade_shadow",return_value="audit") as audit:
            bot.processar_comando(45,"/api_football_identidade_shadow",user_id=44)
            audit.assert_not_called()
            bot.processar_comando(45,"/api_football_identidade_shadow",user_id=45)
            audit.assert_called_once()
            self.assertEqual(bot.enviar_mensagem.call_count,2)
