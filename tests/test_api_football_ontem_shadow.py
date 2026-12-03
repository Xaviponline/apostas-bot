"""Read-only one-request prior-day history probe for API-Football."""
import os
import unittest
from datetime import datetime
from unittest.mock import Mock,patch
from zoneinfo import ZoneInfo
from api_football_ontem_shadow import relatorio_api_football_ontem
from main_competicoes import BotPremiumDiarioCompeticoes

AGORA=datetime(2026,12,3,14,0,tzinfo=ZoneInfo("Europe/Lisbon"))

def res(data, status=200):
    obj=Mock(status_code=status)
    obj.json.return_value=data
    return obj

def plano(usados=6,limite=100,ativo=True):
    return {"errors":[],"response":{
        "subscription":{"active":ativo,"plan":"Free"},
        "requests":{"current":usados,"limit_day":limite},
    }}

def jogo(liga=39,estado="FT",id=160,date="2026-12-02T18:00:00+00:00",fulltime=(2,0)):
    return {
        "fixture":{"id":id,"date":date,"status":{"short":estado}},
        "league":{"id":liga,"season":2026,"name":"Premier League"},
        "teams":{"home":{"id":20,"name":"Casa"},
                 "away":{"id":21,"name":"Fora"}},
        "score":{"fulltime":{"home":fulltime[0],"away":fulltime[1]}},
    }

class ApiFootballOntemTests(unittest.TestCase):
    def setUp(self):
        env=patch.dict(os.environ,{"API_FOOTBALL_KEY":"never-expose-secret-xyz"})
        env.start()
        self.addCleanup(env.stop)
        self.sess=Mock()

    def test_sucesso_por_data_ontem_uma_chamada_faturavel(self):
        self.sess.get.side_effect=[
            res(plano()),
            res({"errors":[],"results":5,"response":[
                jogo(),
                jogo(liga=94,id=161),
                jogo(id=162,estado="AET"),
                jogo(id=163,estado="NS"),
                jogo(id=164,date="2026-12-01T22:00:00+00:00"),
            ]}),
        ]
        texto=relatorio_api_football_ontem(agora=AGORA,sessao=self.sess)
        self.assertEqual(self.sess.get.call_count,2)
        args,kw=self.sess.get.call_args_list[1]
        self.assertEqual(args[0],"https://v3.football.api-sports.io/fixtures")
        self.assertEqual(kw["params"],{"date":"2026-12-02"})
        self.assertEqual(kw["headers"],{"x-apisports-key":"never-expose-secret-xyz"})
        self.assertIn("Jogos devolvidos: 5",texto)
        self.assertIn("FT com placar e IDs verificados: 2",texto)
        self.assertIn("Premier League: 1",texto)
        self.assertIn("Primeira Liga: 1",texto)
        self.assertIn("FT excluídos por data local diferente: 1",texto)
        self.assertIn("extra/penaltis 1",texto)
        self.assertIn("nao_FT 1",texto)
        self.assertIn("Há acesso por data a resultados anteriores",texto)
        self.assertNotIn("never-expose-secret-xyz",texto)

    def test_free_plan_restringe_data_sem_leak(self):
        self.sess.get.side_effect=[
            res(plano()),
            res({"errors":{"plan":"Free plans do not have access to this season. key never-expose-secret-xyz"},"response":[]}),
        ]
        texto=relatorio_api_football_ontem(agora=AGORA,sessao=self.sess)
        self.assertIn("plano não autoriza",texto)
        self.assertIn("não prova acesso a datas anteriores",texto)
        self.assertNotIn("never-expose-secret-xyz",texto)
        self.assertEqual(self.sess.get.call_count,2)

    def test_status_403_nao_faz_calendario(self):
        self.sess.get.return_value=res({},403)
        texto=relatorio_api_football_ontem(agora=AGORA,sessao=self.sess)
        self.assertIn("/status indisponível: HTTP 403",texto)
        self.assertEqual(self.sess.get.call_count,1)

    def test_quota_esgotada_ou_desconhecida_nao_faz_calendario(self):
        for response in (plano(100),plano(usados=1,limite=1),{
            "errors":[],"response":{
                "subscription":{"active":True,"plan":"Free"},
                "requests":{"current":None,"limit_day":100}}}):
            self.sess.get.reset_mock()
            self.sess.get.return_value=res(response)
            texto=relatorio_api_football_ontem(agora=AGORA,sessao=self.sess)
            self.assertIn("Quota indisponível/esgotada",texto)
            self.assertEqual(self.sess.get.call_count,1)

    def test_plano_inativo_nenhuma_data(self):
        self.sess.get.return_value=res(plano(ativo=False))
        texto=relatorio_api_football_ontem(agora=AGORA,sessao=self.sess)
        self.assertIn("Conta inativa",texto)
        self.assertEqual(self.sess.get.call_count,1)

    def test_chave_ausente_nenhum_pedido(self):
        os.environ.pop("API_FOOTBALL_KEY")
        texto=relatorio_api_football_ontem(agora=AGORA,sessao=self.sess)
        self.assertIn("Chave indisponível",texto)
        self.sess.get.assert_not_called()

    def test_vazio_nao_prova_cobertura_historica(self):
        self.sess.get.side_effect=[
            res(plano()),
            res({"errors":[],"results":0,"response":[]}),
        ]
        texto=relatorio_api_football_ontem(agora=AGORA,sessao=self.sess)
        self.assertIn("Nenhum resultado histórico regulamentar validado",texto)
        self.assertEqual(self.sess.get.call_count,2)

    def test_exclusivo_owner(self):
        bot=BotPremiumDiarioCompeticoes.__new__(BotPremiumDiarioCompeticoes)
        bot.username=None
        bot.enviar_mensagem=Mock()
        bot._e_owner_admin=Mock(side_effect=lambda cid,uid: cid==44 and uid==44)
        self.sess.get.return_value=res(plano(usados=100))
        with patch("api_football_ontem_shadow.requests.Session",return_value=self.sess):
            bot.processar_comando(45,"/api_football_ontem",user_id=45)
            bot.processar_comando(44,"/api_football_ontem",user_id=45)
            bot.enviar_mensagem.assert_not_called()
            self.sess.get.assert_not_called()
            bot.processar_comando(44,"/api_football_ontem",user_id=44)
            bot.enviar_mensagem.assert_called_once()
            self.assertIn("Quota indisponível/esgotada",bot.enviar_mensagem.call_args.args[1])
            self.assertEqual(self.sess.get.call_count,1)

if __name__=="__main__":
    unittest.main()
