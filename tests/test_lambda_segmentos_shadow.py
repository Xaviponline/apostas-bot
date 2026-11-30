"""Historical goals segmentation: frozen inputs, no HTTP/writes or model changes."""
import json
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import Mock, patch

from estatisticas_espn import EstatisticasESPN
from lambda_segmentos_shadow import (
    _bucket, _dimensoes, _nb_cauda_5, _poisson_cauda_5,
    relatorio_lambda_segmentos,
)
from lambda_prospectivo_shadow import criar_registo
from main_competicoes import BotPremiumDiarioCompeticoes


def _reg(i=1, kickoff=None, capture=None, gc=2, gf=1,
         lc=1.3, lf=1.4, baseline=True):
    kickoff = kickoff or datetime(2026, 11, 29, 19, tzinfo=timezone.utc)
    capture = capture or kickoff - timedelta(hours=5)
    jogo = {
        "id": 960000+i, "timestamp": kickoff.timestamp(),
        "casa_id": 900+i, "fora_id": 2500+i,
        "casa": f"Casa{i}", "fora": f"Fora{i}", "liga_codigo": "eng.1",
    }
    analise = {
        "jogo": jogo, "liga_codigo": "eng.1",
        "lambda_casa": lc, "lambda_fora": lf,
        "media_liga_casa": 1.6, "media_liga_fora": 1.3,
        "probabilidades": EstatisticasESPN._probabilidades(lc,lf),
    }
    snapshot = criar_registo(analise)
    snapshot.pop("comparador_golos_v1", None)
    if not baseline:
        snapshot["media_liga_casa"] = None
    snapshot["capturado_em_utc"] = capture.isoformat()
    result = {
        "chave": snapshot["chave"], "jogo": snapshot["jogo"],
        "liga_codigo": snapshot["liga_codigo"],
        "golos_casa": gc, "golos_fora": gf,
        "fonte": "ESPN_STATUS_FINAL",
    }
    return snapshot, result


def _save(path, rows):
    path.write_text(
        "".join(json.dumps(r,ensure_ascii=False)+"\n" for r in rows),
        encoding="utf-8"
    )


class SegmentosGoalsTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.path = self.root/"lambda_prospectivo_shadow.jsonl"
        self.res = self.root/"lambda_prospectivo_resultados.jsonl"

    def test_tail_probabilities_plausible_and_monotonic(self):
        for mu in (0.5, 1.8, 2.8, 4.5):
            p = _poisson_cauda_5(mu)
            q = _nb_cauda_5(mu)
            self.assertTrue(0 <= p <= 1)
            self.assertTrue(0 <= q <= 1)
        self.assertLess(_poisson_cauda_5(2.0), _poisson_cauda_5(3.0))
        self.assertGreater(_nb_cauda_5(2.8), _poisson_cauda_5(2.8))

    def test_bucket_boundaries_are_fixed_from_inputs(self):
        base = {
            "lambda": 2.7,"lc": 1.3,"lf": 1.4,"base_liga": 3.0,
            "p": {"poisson": {"Under 3.5 Golos": .65}},
        }
        got = _dimensoes(base)
        self.assertEqual(got["lambda_total"],"2,50–3,29")
        self.assertEqual(got["desequilibrio"],"<25%")
        self.assertEqual(got["relacao_liga"],"85–114%")
        self.assertEqual(got["prob_under"],"55–69%")
        base["base_liga"] = None
        self.assertNotIn("relacao_liga",_dimensoes(base))

    def test_no_file_or_missing_final_never_fabricates(self):
        self.assertIn("Sem histórico Lambda",relatorio_lambda_segmentos(self.path))
        a,_ = _reg()
        _save(self.path,[a])
        msg = relatorio_lambda_segmentos(self.path)
        self.assertIn("Sem resultados ESPN exatos",msg)
        self.assertNotIn("5+ GOLOS",msg)

    def test_counts_only_confirmed_pregame_before_cut(self):
        rows=[]
        ends=[]
        for i in range(18):
            r,f=_reg(i+1, gc=3 if i%3==0 else 0,gf=2)
            rows.append(r);ends.append(f)
        late,f_late=_reg(
            20,kickoff=datetime(2026,11,30,18,tzinfo=timezone.utc),
            capture=datetime(2026,11,30,9,10,tzinfo=timezone.utc))
        rows.append(late);ends.append(f_late)
        _save(self.path,rows);_save(self.res,ends)
        msg=relatorio_lambda_segmentos(self.path)
        self.assertIn("Jogos com final ESPN exato: 18 | dias: 1",msg)
        self.assertIn("6/18 (33.3%)",msg)
        self.assertIn("INTENSIDADE ESPERADA",msg)
        self.assertIn("n=18 | λ 2.70",msg)
        self.assertIn("sem baseline válido: 0",msg)
        self.assertIn("Menos de 5 dias",msg)
        self.assertNotIn("19 | dias",msg)

    def test_excludes_missing_baseline_only_from_comparison(self):
        a,b=_reg(1,baseline=False)
        _save(self.path,[a]);_save(self.res,[b])
        msg=relatorio_lambda_segmentos(self.path)
        self.assertIn("Jogos com final ESPN exato: 1",msg)
        self.assertIn("sem baseline válido: 1",msg)

    def test_conflicting_espn_and_invalid_lambda_refused(self):
        a,f=_reg(1)
        b,g=_reg(2)
        b["lambda_casa"]=3.2
        _save(self.path,[a,b]);_save(self.res,[f,dict(f,golos_casa=6),g])
        msg=relatorio_lambda_segmentos(self.path)
        self.assertIn("Sem resultados ESPN exatos",msg)

    def test_strict_read_only_and_no_requests(self):
        a,f=_reg(1)
        _save(self.path,[a]);_save(self.res,[f])
        before=(self.path.read_bytes(),self.res.read_bytes())
        with patch("requests.sessions.Session.get",side_effect=AssertionError("HTTP")):
            msg=relatorio_lambda_segmentos(self.path)
        self.assertIn("Jogos com final ESPN exato: 1",msg)
        self.assertIn("não são filtros comerciais",msg.lower())
        self.assertEqual(before,(self.path.read_bytes(),self.res.read_bytes()))

    def test_sensitivity_by_day_when_enough_days(self):
        start=datetime(2026,11,20,19,tzinfo=timezone.utc)
        rows=[];ends=[]
        for i in range(30):
            r,f=_reg(i+1,kickoff=start+timedelta(days=i//5),
                     gc=(i%3)+1,gf=1)
            rows.append(r);ends.append(f)
        _save(self.path,rows);_save(self.res,ends)
        msg=relatorio_lambda_segmentos(self.path)
        self.assertIn("dias: 6",msg)
        self.assertIn("Dias excluídos individualmente: 6",msg)
        self.assertIn("Δ mínimo",msg)

    def test_owner_only_command(self):
        a,f=_reg()
        _save(self.path,[a]);_save(self.res,[f])
        bot=BotPremiumDiarioCompeticoes.__new__(BotPremiumDiarioCompeticoes)
        bot.previsoes=Mock(path=self.root/"previsoes.json")
        bot.owner_id=bot.chat_id=55
        bot.username=None
        bot.enviar_mensagem=Mock()
        bot.processar_comando(54,"/lambda_segmentos",user_id=54)
        bot.processar_comando(55,"/lambda_segmentos",user_id=54)
        bot.enviar_mensagem.assert_not_called()
        bot.processar_comando(55,"/lambda_segmentos",user_id=55)
        bot.enviar_mensagem.assert_called_once()
        self.assertIn("DIAGNÓSTICO POR SEGMENTOS",bot.enviar_mensagem.call_args.args[1])


if __name__=="__main__":
    unittest.main()
