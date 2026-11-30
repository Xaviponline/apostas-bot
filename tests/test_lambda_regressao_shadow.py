"""Historical goals: shrink lambdas to frozen league baseline, no model changes."""
import json
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import Mock, patch

from estatisticas_espn import EstatisticasESPN
from lambda_prospectivo_shadow import criar_registo
from lambda_regressao_shadow import _mix_lambdas, relatorio_lambda_regressao
from main_competicoes import BotPremiumDiarioCompeticoes


def _exemplo(i=1, kickoff=None, capture=None, casa_lambda=1.1, fora_lambda=1.9,
             base_casa=1.7, base_fora=1.1, golos=(2,2)):
    kickoff = kickoff or datetime(2026, 11, 29, 19, tzinfo=timezone.utc)
    captura = capture or kickoff - timedelta(hours=5)
    jogo = {
        "id": 810000+i, "timestamp": kickoff.timestamp(),
        "casa_id": 900+i, "fora_id": 1800+i,
        "casa":f"Casa{i}", "fora":f"Fora{i}", "liga_codigo":"eng.1",
    }
    analise = {
        "jogo":jogo, "liga_codigo":"eng.1",
        "lambda_casa":casa_lambda, "lambda_fora":fora_lambda,
        "media_liga_casa":base_casa, "media_liga_fora":base_fora,
        "probabilidades":EstatisticasESPN._probabilidades(casa_lambda,fora_lambda),
    }
    snap = criar_registo(analise)
    snap.pop("comparador_golos_v1",None)
    snap["capturado_em_utc"] = captura.isoformat()
    result = {
        "versao":1, "chave":snap["chave"], "jogo":snap["jogo"],
        "liga_codigo":snap["liga_codigo"], "golos_casa":golos[0],
        "golos_fora":golos[1], "fonte":"ESPN_STATUS_FINAL",
    }
    return snap,result


def _salvar(path, rows):
    path.write_text("".join(json.dumps(r,ensure_ascii=False)+"\n" for r in rows),
                    encoding="utf-8")


class LambdaRegressaoShadowTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root=Path(temp.name)
        self.path=self.root/"lambda_prospectivo_shadow.jsonl"
        self.res=self.root/"lambda_prospectivo_resultados.jsonl"

    def test_pesos_regressam_casa_e_fora_separadamente(self):
        jogo={"lc":1.1,"lf":1.9,"base_casa":1.7,"base_fora":1.1}
        a=_mix_lambdas(jogo,.75)
        b=_mix_lambdas(jogo,.50)
        self.assertAlmostEqual(a["casa"],1.25)
        self.assertAlmostEqual(a["fora"],1.70)
        self.assertAlmostEqual(b["casa"],1.40)
        self.assertAlmostEqual(b["fora"],1.50)
        self.assertAlmostEqual(a["mu"],2.95)
        self.assertAlmostEqual(b["mu"],2.9)
        for modelo in (a,b):
            self.assertAlmostEqual(modelo["probs"]["Under 2.5 Golos"]+
                                   modelo["probs"]["Over 2.5 Golos"],1.0)

    def test_pesos_nao_autorizados_recusados(self):
        jogo={"lc":1.1,"lf":1.9,"base_casa":1.7,"base_fora":1.1}
        for v in (0.0,0.6,1.0):
            with self.assertRaises(ValueError):
                _mix_lambdas(jogo,v)

    def test_baselines_invalidas_nao_geram_modelo(self):
        jogo={"lc":1.1,"lf":1.9,"base_casa":1.7,"base_fora":1.1}
        for valor in (None, float("nan"), 0, False, float("inf"), -1):
            tmp=dict(jogo,base_casa=valor)
            self.assertIsNone(_mix_lambdas(tmp,.75))

    def test_sem_ficheiro_ou_finais_espn_nao_inventa(self):
        self.assertIn("Histórico Lambda indisponível",relatorio_lambda_regressao(self.path))
        snap,final=_exemplo()
        _salvar(self.path,[snap])
        msg=relatorio_lambda_regressao(self.path)
        self.assertIn("comparáveis 0",msg)
        self.assertIn("Sem pares",msg)

    def test_analisa_pares_strict_same_games_sem_http_ou_escrita(self):
        snaps=[];finais=[]
        for i in range(25):
            s,f=_exemplo(i+1,golos=(1,3) if i%2 else (1,1))
            snaps.append(s);finais.append(f)
        _salvar(self.path,snaps);_salvar(self.res,finais)
        before=(self.path.read_bytes(),self.res.read_bytes())
        with patch("requests.sessions.Session.get",side_effect=AssertionError("HTTP proibido")):
            msg=relatorio_lambda_regressao(self.path)
        self.assertIn("comparáveis 25",msg)
        self.assertIn("Poisson original",msg)
        self.assertIn("75% λ + 25% liga",msg)
        self.assertIn("50% λ + 50% liga",msg)
        self.assertIn("SEGMENTOS",msg)
        self.assertIn("UNDER 2.5 / OVER 2.5",msg)
        self.assertIn("Sem intervalo por dia",msg)
        self.assertEqual((self.path.read_bytes(),self.res.read_bytes()),before)

    def test_exclui_futuro_e_captura_tardia(self):
        old, fo=_exemplo(1)
        new, fn=_exemplo(2,kickoff=datetime(2026,11,30,18,tzinfo=timezone.utc),
                         capture=datetime(2026,11,30,9,10,tzinfo=timezone.utc))
        late, fl=_exemplo(3,capture=datetime(2026,11,29,20,tzinfo=timezone.utc))
        _salvar(self.path,[old,new,late])
        _salvar(self.res,[fo,fn,fl])
        msg=relatorio_lambda_regressao(self.path)
        self.assertIn("comparáveis 1",msg)

    def test_missing_league_baseline_does_not_change_other_rows(self):
        s1,f1=_exemplo(1)
        s2,f2=_exemplo(2)
        s2["media_liga_fora"]=None
        _salvar(self.path,[s1,s2])
        _salvar(self.res,[f1,f2])
        msg=relatorio_lambda_regressao(self.path)
        self.assertIn("finais ESPN exatos |",msg)
        self.assertIn("comparáveis 1",msg)
        self.assertIn("baselines ausentes 1",msg)

    def test_duplicate_and_conflict_rejected(self):
        s1,f1=_exemplo(1)
        s2,f2=_exemplo(2)
        _salvar(self.path,[s1,s1,s2])
        _salvar(self.res,[f1,dict(f1,golos_casa=9),f2])
        msg=relatorio_lambda_regressao(self.path)
        self.assertIn("comparáveis 1",msg)

    def test_leave_one_day_out_only_diagnostic(self):
        snaps=[];finais=[]
        base=datetime(2026,11,17,19,tzinfo=timezone.utc)
        for i in range(90):
            s,f=_exemplo(i+1,kickoff=base+timedelta(days=i//15),golos=(1,1) if i%2 else (4,1))
            snaps.append(s);finais.append(f)
        _salvar(self.path,snaps);_salvar(self.res,finais)
        msg=relatorio_lambda_regressao(self.path)
        self.assertIn("comparáveis 90",msg)
        self.assertIn("IC exploratório",msg)
        self.assertIn("Exclusão individual de dias",msg)
        self.assertIn("NÃO OOS",msg)

    def test_apenas_owner(self):
        s,f=_exemplo()
        _salvar(self.path,[s]);_salvar(self.res,[f])
        bot=BotPremiumDiarioCompeticoes.__new__(BotPremiumDiarioCompeticoes)
        bot.previsoes=Mock(path=self.root/"previsoes.json")
        bot.owner_id=bot.chat_id=55
        bot.username=None
        bot.enviar_mensagem=Mock()
        bot.processar_comando(54,"/lambda_regressao",user_id=54)
        bot.processar_comando(55,"/lambda_regressao",user_id=54)
        bot.enviar_mensagem.assert_not_called()
        bot.processar_comando(55,"/lambda_regressao",user_id=55)
        bot.enviar_mensagem.assert_called_once()
        self.assertIn("REGRESSÃO À MÉDIA",bot.enviar_mensagem.call_args.args[1])


if __name__=="__main__":
    unittest.main()
