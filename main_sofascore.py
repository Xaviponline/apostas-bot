"""Bot privado: jogos reais, análise premium beta e registo de apostas."""
from datetime import datetime, timezone
from zoneinfo import ZoneInfo
from pathlib import Path
import logging
from math import isfinite
from contextlib import nullcontext
import os
import re
import shlex
import time
import requests
from gestor_apostas import GestorApostas
from rastreador_resultados import RastreadorResultados
from analisador_inteligente import AnalisadorInteligente
from analise_owner_entrega import EntregaAnaliseOwner, resumo_analises_hoje
from buscador_jogos_reais import BuscadorJogosReais
from odds_auditoria import AuditoriaOdds
from odds_betano import OddsBetano
from analise_auto_diaria import AgendadorAnaliseDiaria
from previsoes_premium import RegistoPrevisoes

AJUDA = '''🤖 BOT DE APOSTAS — PREMIUM BETA
/start ou /ajuda — Ajuda
/id — Ver o teu ID e o ID desta conversa
/jogos — Consultar jogos reais de hoje (hora de Portugal; ESPN + fallback SofaScore)
/analisa — Relatório premium compacto dos jogos de hoje
/analise_auto_status — Estado do agendamento diário das 09:00 (admin)
/analises_hoje — Análises guardadas dos jogos por começar, sem novas APIs (admin)
/publicacoes_prejogo — Estado das publicações faseadas 2h30 antes (admin)
/resultados_previsoes — Balanços dos jogos liquidados que foram publicados (admin)
/confianca_modelo — Avaliar taxas de acerto, calibração e Brier por nível de confiança (admin)
/v14_calibracao — Teste temporal V1.4 SHADOW e cobertura/idade das odds (admin; sem APIs)
/analisa_full — Relatório técnico completo do mesmo modelo
/performance — Liquidar previsões passadas e mostrar auditoria do modelo
/v12_status — Centro de controlo da validação V1.2 (apenas leitura)
/modelo_lab — Auditoria técnica do modelo e telemetria para a futura V1.3 (admin)
/v13_audit — Cruzar telemetria liquidada para desenhar a V1.3 sem alterar o motor (admin)
/v13_shadow — Comparar calibração Shadow com a V1.2 fora da amostra (admin)
/v13_top5 — Testar prospetivamente apenas os ranks #1–5 sem alterar a V1.2 (admin)
/v13_comercial — Gate prospetivo Top5 + VALUE, ROI e CLV (admin)
/v14_under35 [resumo|1|2|SNAPSHOT] — Inputs originais das picks Under 3.5 da coorte V1.3 (admin; sem APIs)
/v13_pendente [verificar] — Identificar a entrada pendente; opção ESPN sem liquidação (admin)
/v13_prova_preco SNAPSHOT — Comparar entrada, fecho CLV e rastreio do mesmo evento (admin)
/v13_robustez — Incerteza e concentração de risco da coorte V1.3 (admin; sem API)
/lab_export — Enviar cópia sanitizada dos snapshots para o Research Lab (admin)
/lambda_hoje — Validar resultados ESPN dos jogos de hoje, sem odds (admin; máx. 12 ligas)
/lambda_pendentes — Verificar resultados ESPN dos últimos 3 dias (admin; máx. 12 consultas)
/lab_status — Champion vs Challengers, drift e MLflow (admin)
/lab_drift — Diagnóstico detalhado de drift por variável, mercado e liga (admin)
/lab_drift_segmentado — Drift dentro dos mesmos mercados/ligas, Brier e cobertura (admin)
/lab_top5 — Comparar Champion vs Challengers apenas no Top5 OOS (admin)
/carteira — Carteira shadow de picks com valor confirmado (admin)
/clv — Auditoria de Closing Line Value (admin)
/clv_diagnostico — Estado e ausências dos fechos CLV da coorte V1.3 (admin)
/painel — Estado geral diário e alertas comerciais (admin)
/sync_valor — Atualizar estado de valor/fecho sem alterar a odd inicial (admin)
/integridade — Verificar hashes dos snapshots novos (admin)
/picks — Ver a área de picks Premium já congeladas
/plano — Ver o estado/validade do acesso Premium
/clientes — Listar clientes Premium (admin)
/cliente_add USER_ID DIAS — Ativar ou renovar cliente (admin)
/cliente_del USER_ID — Desativar cliente (admin)
/odds — Listar eventos com odds Betano, se uma fonte de odds estiver configurada
/odds ID — Consultar mercados/odds Betano desse evento
/odds_status — Ver quota usada/restante da fonte de odds
/odds_cobertura — Cobertura observada Betano por liga/mercado, sem API (admin)
/odds_falhas [RANKING] — Diagnóstico passivo por jogo, sem pedidos API (admin)
/odds_investigar RANKING — Diagnóstico dirigido por equipa, com 1 consulta fixtures (admin)
/odds_nomes [AAAA-MM-DD] RANKING — Nomes/IDs OddsPapi, 1 consulta (admin; aceita data anterior)
/odds_verificacao — Alertas de odds/EV anómalos e contexto do fixture (admin)
/quota_plano — Consumo local por operação e prioridade para CLV (admin)
/backup_status — Ultima copia local e integridade SHA-256 (admin)
/monitor_status — Heartbeat e tarefas automaticas em atraso (admin)
/backup_externo_status — Ultima copia cifrada e verificada fora do Railway (admin)
/vigilancia_externa_status — Estado local dos pings Healthchecks.io (admin)
/rotinas_status — Liquidacao ESPN automatica e resumo matinal OWNER (admin)
/odds_rastreio — Referencias observadas de fixture/mercado/selecao (admin)
/odds_rastreio_evento AAAA-MM-DD Casa vs Fora | Mercado — Pesquisar rastreio local exato (admin; sem API)
/v14_alertas [coorte|futuros|399] — Discrepâncias de probabilidades/odds (admin; SHADOW sem API)
/v14_favoritismo [coorte|631] — PPG contra golos esperados na V1.3 (admin; SHADOW sem API)
/lambda_cobertura — Auditar resultados independentes Lambda sem novas APIs (admin; SHADOW)
/lambda_golos_nb — Comparar Poisson vs NB2 de golos em capturas desde 30/11 às 09:00 (admin; SHADOW)
/lambda_backtest — Comparar Poisson/NB2 e λ×1,10 em históricos pré-corte (admin; exploratório, sem APIs)
/lambda_segmentos — Diagnóstico histórico por λ, desequilíbrio, liga e cauda 5+ golos (admin; SHADOW)
/lambda_regressao — Backtest λ aproximados à média da liga (admin; SHADOW, sem APIs)
/lambda_regressao_futura — Validação independente Poisson original vs λ 50/50 desde 01/12 (admin; SHADOW)
/lambda_dados — Diagnóstico ESPN: qualidade, finais e força dos adversários (admin; SHADOW)
/lambda_espn_eventos — IDs ESPN sem final regulamentar comprovado e impacto em λ (admin; SHADOW)
/api_football_status — Verificar chave e quota API-Football (OWNER; /status sem quota)
/api_football_motor_shadow [10|30|60] — Motor multilígas em SHADOW: apenas quando plano e quota autorizam; N+1 chamadas, sem odds/gravacoes (OWNER)
/api_football_teste — Testar calendário API-Football (OWNER; 1 pedido da quota)
/api_football_historicos — Teste de amostras FT por 5 ligas (OWNER; até 5 pedidos, SHADOW)
/api_football_ontem — Teste de históricos por data anterior (OWNER; 1 pedido, SHADOW)
/api_football_cobertura [7|14|30] — Cobertura histórica por dias, amostras locais (OWNER; 1 pedido/dia, SHADOW)
/csv_historicos_teste — Testar CSV 2026/27 das 5 ligas prioritárias (OWNER; sem API, SHADOW)
/lambda_regressao — Testar retrospetivamente aproximação de λ à média da liga (admin; SHADOW)
/lambda_recuperar [N] — Pré-visualizar recuperação; executar N usa até seis consultas públicas ESPN (admin; SHADOW)
/add_aposta "Jogo" "Mercado" ODD VALOR — Registar uma aposta já feita
/resultados — Histórico e contas
/score ID ganhou|perdeu|anulada — Registar resultado
/score ID 2-1 — Resultado final no tempo regulamentar (inclui compensação)
/status — Estado do bot

No /analisa, a odd mínima é o preço a partir do qual o modelo aponta para uma margem teórica de 5%.
As previsões ficam guardadas antes do jogo para auditoria; não são reescritas depois.
ROI/EV só são mostrados quando existirem odds reais guardadas no momento da previsão.
As probabilidades são estimativas estatísticas e não garantias.
As apostas não são colocadas na Betano pelo bot.'''


class BotPremiumReal:
    ODDS_AUTO_INTERVALO_SEG = 2 * 60 * 60
    ODDS_AUTO_JANELA_SEG = 4 * 60 * 60
    CLV_AUTO_INTERVALO_SEG = 20 * 60
    CLV_AUTO_JANELA_SEG = 30 * 60
    CLV_AUTO_MAX_FALLBACK = 4
    CLV_TARDIO_JANELA_SEG = 10 * 60
    CLV_TARDIO_INTERVALO_SEG = 5 * 60
    CLV_TARDIO_MAX_FALLBACK = 2
    ODDS_AUTO_MAX_FALLBACK = 5
    # Preservar quota para os fechos CLV oficiais; nao altera sinais/modelo.
    ODDS_AUTO_RESERVA_CLV = 25
    CLV_TARDIO_RESERVA_CLV = 10
    JOGOS_RETRY_VAZIO_SEG = 1.0

    def __init__(self, token=None, gestor=None, owner_id=None, chat_id=None, session=None, buscador=None, odds=None, analisador=None, previsoes=None):
        self.token = token or (os.getenv('TELEGRAM_BOT_TOKEN') or os.getenv('TELEGRAM_TOKEN', '')).strip()
        if not self.token:
            raise ValueError('Configura TELEGRAM_BOT_TOKEN nas variáveis do serviço.')
        self.owner_id = int(owner_id or os.getenv('OWNER_USER_ID', '0'))
        self.chat_id = int(chat_id or os.getenv('ALLOWED_CHAT_ID', '0'))
        self.base_url = f'https://api.telegram.org/bot{self.token}'
        self.gestor = gestor or GestorApostas()
        self.rastreador = RastreadorResultados()
        self.session = session or requests.Session()
        self.buscador = buscador or BuscadorJogosReais()
        self.odds = odds or OddsBetano()
        self.analisador = analisador or AnalisadorInteligente(self.buscador)
        self.previsoes = previsoes or RegistoPrevisoes()
        self.username = None
        self._proxima_captura_odds = 0.0
        self._proxima_captura_clv = 0.0
        self._proxima_captura_clv_tardio = 0.0
        caminho_previsoes = getattr(self.previsoes, 'path', None)
        marcador = Path(caminho_previsoes).with_name('analise_diaria_auto.json') if caminho_previsoes else None
        self._agenda_analise_diaria = AgendadorAnaliseDiaria(marcador)
        entrega = Path(caminho_previsoes).with_name("analise_owner_entrega.json") if caminho_previsoes else None
        self._entrega_analise_owner = EntregaAnaliseOwner(entrega)

    def api(self, metodo, data):
        r = self.session.post(f'{self.base_url}/{metodo}', json=data, timeout=(5, 40))
        if r.status_code != 200:
            raise RuntimeError(f'Telegram HTTP {r.status_code}')
        payload = r.json()
        if not payload.get('ok'):
            raise RuntimeError('O Telegram recusou o pedido.')
        return payload['result']

    @staticmethod
    def _telegram_units(texto):
        return len(texto.encode('utf-16-le')) // 2

    @classmethod
    def _cortar_bloco(cls, texto, limite):
        partes, atual, unidades = [], [], 0
        for char in texto:
            u = 2 if ord(char) > 0xFFFF else 1
            if atual and unidades + u > limite:
                partes.append(''.join(atual))
                atual, unidades = [], 0
            atual.append(char)
            unidades += u
        if atual:
            partes.append(''.join(atual))
        return partes

    @classmethod
    def _dividir_texto(cls, texto, limite=3900):
        """Divide preferencialmente entre cartões/parágrafos."""
        if cls._telegram_units(texto) <= limite:
            return [texto]

        saida, atual = [], ''
        paragrafos = texto.split('\n\n')
        for paragrafo in paragrafos:
            bloco = paragrafo if not atual else '\n\n' + paragrafo
            if cls._telegram_units(atual + bloco) <= limite:
                atual += bloco
                continue
            if atual:
                saida.append(atual)
                atual = ''
            if cls._telegram_units(paragrafo) <= limite:
                atual = paragrafo
                continue
            linhas = paragrafo.splitlines(keepends=True)
            parcial = ''
            for linha in linhas:
                if cls._telegram_units(parcial + linha) <= limite:
                    parcial += linha
                    continue
                if parcial:
                    saida.append(parcial.rstrip('\n'))
                    parcial = ''
                if cls._telegram_units(linha) <= limite:
                    parcial = linha
                else:
                    saida.extend(cls._cortar_bloco(linha, limite))
            atual = parcial.rstrip('\n')
        if atual:
            saida.append(atual)
        return [p for p in saida if p]

    @staticmethod
    def _filtrar_data_portugal(jogos, data_iso=None):
        """Mantém apenas eventos cuja data em Europe/Lisbon corresponde ao dia pedido."""
        alvo = data_iso or datetime.now(ZoneInfo('Europe/Lisbon')).strftime('%Y-%m-%d')
        saida = []
        for jogo in jogos or []:
            ts = jogo.get('timestamp') if isinstance(jogo, dict) else None
            if not isinstance(ts, (int, float)):
                continue
            data_local = datetime.fromtimestamp(ts, tz=timezone.utc).astimezone(
                ZoneInfo('Europe/Lisbon')
            ).strftime('%Y-%m-%d')
            if data_local == alvo:
                saida.append(jogo)
        return saida

    def _jogos_hoje_portugal(self):
        data_iso = datetime.now(ZoneInfo('Europe/Lisbon')).strftime('%Y-%m-%d')
        for tentativa in range(2):
            jogos = self.buscador.buscar_todos_jogos_hoje(data_iso)
            filtrados = self._filtrar_data_portugal(jogos, data_iso)
            if filtrados:
                return filtrados
            if tentativa == 0:
                logging.warning(
                    'JOGOS | listagem vazia na primeira tentativa; repetir em %.1fs',
                    self.JOGOS_RETRY_VAZIO_SEG,
                )
                time.sleep(self.JOGOS_RETRY_VAZIO_SEG)
        return []

    def _enriquecer_com_cobertura(self, selecoes, **kwargs):
        """Enriquece como antes e regista telemetria passiva fora dos snapshots."""
        saida = AuditoriaOdds(self.odds).enriquecer(selecoes, **kwargs)
        if getattr(self.odds, "provider", None) != "oddspapi":
            return saida
        caminho_previsoes = getattr(self.previsoes, "path", None)
        if caminho_previsoes is None:
            return saida
        try:
            from odds_cobertura import ObservatorioCobertura
            destino = Path(caminho_previsoes).with_name("odds_cobertura.json")
            ObservatorioCobertura(destino).registar(saida)
            from odds_verificacao import VerificacaoOdds
            VerificacaoOdds(Path(caminho_previsoes).with_name("odds_verificacoes.json")).registar(saida)
            from odds_rastreio import RastreioOdds
            RastreioOdds(Path(caminho_previsoes).with_name("odds_rastreio.jsonl")).registar(
                saida, operacao=str(getattr(self.odds, "_operacao_odds", "ODDS"))
            )
        except (OSError, RuntimeError, ValueError, TypeError, OverflowError):
            # A telemetria nao pode impedir a recolha de odds nem o CLV.
            logging.warning("ODDS_COBERTURA | registo local indisponivel")
        return saida

    def _guardar_lambda_memoria(self):
        from lambda_prospectivo_shadow import guardar_registos
        caminho = getattr(self.previsoes, "path", None)
        analises = getattr(self.analisador, "ultimas_analises_shadow", [])
        if not caminho:
            raise ValueError("Sem caminho persistente Lambda")
        destino = Path(caminho).with_name("lambda_prospectivo_shadow.jsonl")
        return guardar_registos(destino, analises)

    def _guardar_lambda_auto(self):
        try:
            gravados = self._guardar_lambda_memoria()
            logging.info("LAMBDA_SHADOW | auto | gravados=%s", gravados)
        except (OSError, RuntimeError, ValueError, TypeError, KeyError, OverflowError, AttributeError):
            logging.exception("LAMBDA_SHADOW | falha automatica")

    def _guardar_lambda_resultados_auto(self):
        try:
            from lambda_resultados_shadow import guardar_resultados
            caminho = Path(self.previsoes.path)
            n = guardar_resultados(
                caminho.with_name("lambda_prospectivo_shadow.jsonl"),
                caminho.with_name("lambda_prospectivo_resultados.jsonl"),
                getattr(self.analisador, "ultimos_historicos_shadow", {}),
            )
            logging.info("LAMBDA_RESULTADOS_SHADOW | gravados=%s", n)
        except (OSError, RuntimeError, ValueError, TypeError, KeyError, OverflowError, AttributeError):
            logging.exception("LAMBDA_RESULTADOS_SHADOW | falha isolada")

    def _executar_analise(self, tecnica=False):
        jogos = self._jogos_hoje_portugal()
        if not jogos:
            return self.buscador.formatar_jogos(jogos)
        selecoes = self.analisador.gerar_todas_apostas(jogos)
        self._guardar_lambda_auto()
        self._guardar_lambda_resultados_auto()
        try:
            selecoes = self._enriquecer_com_cobertura(selecoes)
        except (RuntimeError, ValueError, TypeError):
            # Odds são opcionais; falhas nesta camada nunca bloqueiam a V1.
            pass
        if tecnica:
            resposta = self.analisador.gerar_relatorio_tecnico(jogos, selecoes=selecoes)
        else:
            resposta = self.analisador.gerar_relatorio(jogos, selecoes=selecoes)
        novas = self.previsoes.registar(selecoes)
        if novas:
            resposta += f'\n\n🧾 Auditoria: {novas} nova(s) previsão(ões) guardada(s) antes dos jogos.'
        return resposta

    def _selecoes_sem_odd_proximas(self):
        """Reconstrói snapshots pendentes sem odd, apenas antes do início do jogo."""
        if not self.odds.configurada:
            return []

        agora = datetime.now(ZoneInfo('Europe/Lisbon'))
        agora_ts = agora.timestamp()
        limite_ts = agora_ts + self.ODDS_AUTO_JANELA_SEG
        selecoes = []

        for p in self.previsoes.dados.get('previsoes', []):
            # Timestamp absoluto permite jogos após a meia-noite local.
            if p.get('estado') != 'pendente':
                continue
            if self.previsoes._odd_real_valida(p.get('odd_real')) is not None:
                continue
            ts = p.get('timestamp_jogo')
            if not isinstance(ts, (int, float)):
                continue
            if float(ts) <= agora_ts or float(ts) > limite_ts:
                continue
            try:
                prob = float(p['probabilidade'])
                qualidade = int(p['qualidade'])
                odd_justa = float(p['odd_justa'])
                odd_minima = float(p['odd_minima'])
            except (KeyError, TypeError, ValueError):
                continue

            selecoes.append(
                {
                    'jogo': {
                        'id': p.get('event_id'),
                        'casa': p.get('casa') or '?',
                        'fora': p.get('fora') or '?',
                        'liga': p.get('liga') or 'Competição',
                        'timestamp': ts,
                    },
                    'mercado': p.get('mercado') or 'Mercado desconhecido',
                    'probabilidade': prob,
                    'qualidade': qualidade,
                    'odd_justa': odd_justa,
                    'odd_minima': odd_minima,
                    'ranking_modelo': p.get('ranking_modelo'),
                }
            )
        selecoes.sort(
            key=lambda s: (
                int(s.get('ranking_modelo') or 999),
                float((s.get('jogo') or {}).get('timestamp') or 0),
            )
        )
        return selecoes

    def _capturar_odds_pendentes(self):
        """Anexa a primeira odd válida aos snapshots; nunca recria previsões."""
        selecoes = self._selecoes_sem_odd_proximas()
        if not selecoes:
            return 0

        antes = sum(
            1
            for p in self.previsoes.dados.get('previsoes', [])
            if self.previsoes._odd_real_valida(p.get('odd_real')) is not None
        )
        enriquecidas = self._enriquecer_com_cobertura(
            selecoes,
            fallback_individual_ausentes=True,
            max_fallback_individual=self.ODDS_AUTO_MAX_FALLBACK,
        )
        self.previsoes.registar(enriquecidas)
        depois = sum(
            1
            for p in self.previsoes.dados.get('previsoes', [])
            if self.previsoes._odd_real_valida(p.get('odd_real')) is not None
        )
        capturadas = max(depois - antes, 0)
        if capturadas:
            logging.info('ODDS_AUTO | %s odd(s) congelada(s) antes do jogo', capturadas)
        return capturadas

    def _selecoes_clv_proximas(self, tardio=False):
        """Reconstrói apenas entradas de valor sem fecho nos últimos minutos."""
        if not self.odds.configurada:
            return []

        agora = datetime.now(ZoneInfo('Europe/Lisbon'))
        agora_ts = agora.timestamp()
        limite_ts = agora_ts + (self.CLV_TARDIO_JANELA_SEG if tardio else self.CLV_AUTO_JANELA_SEG)
        # O timestamp e a fonte de verdade: um jogo logo apos a meia-noite
        # entra na janela T-30m ainda durante o dia local anterior.
        selecoes = []

        for p in self.previsoes.dados.get('previsoes', []):
            if p.get('estado') != 'pendente':
                continue
            if self.previsoes._odd_entrada_valor(p) is None:
                continue
            tem_fecho = self.previsoes._odd_real_valida(p.get('odd_fecho')) is not None
            if tardio:
                if not tem_fecho or self.previsoes._odd_real_valida(p.get('odd_fecho_tardio')) is not None:
                    continue
            elif tem_fecho:
                continue
            ts = p.get('timestamp_jogo')
            if not isinstance(ts, (int, float)):
                continue
            # Não aceitar timestamps inválidos (NaN/infinito) ou fora da janela.
            inicio_ts = float(ts)
            if not isfinite(inicio_ts) or not agora_ts < inicio_ts <= limite_ts:
                continue
            try:
                prob = float(p['probabilidade'])
                qualidade = int(p['qualidade'])
                odd_justa = float(p['odd_justa'])
                odd_minima = float(p['odd_minima'])
            except (KeyError, TypeError, ValueError):
                continue

            selecoes.append(
                {
                    'jogo': {
                        'id': p.get('event_id'),
                        'casa': p.get('casa') or '?',
                        'fora': p.get('fora') or '?',
                        'liga': p.get('liga') or 'Competição',
                        'timestamp': ts,
                    },
                    'mercado': p.get('mercado') or 'Mercado desconhecido',
                    'probabilidade': prob,
                    'qualidade': qualidade,
                    'odd_justa': odd_justa,
                    'odd_minima': odd_minima,
                }
            )
        # Com fallback individual limitado, atender primeiro jogos que arrancam
        # mais cedo. Não acrescenta rondas de pedidos nem altera mercados.
        selecoes.sort(key=lambda s: (
            float(s["jogo"]["timestamp"]),
            str(s["jogo"].get("id") or ""),
            str(s.get("mercado") or ""),
        ))
        return selecoes

    def _capturar_clv_pendentes(self, selecoes=None):
        """Guarda uma aproximação automática ao fecho sem alterar a odd inicial."""
        candidatas = list(selecoes) if selecoes is not None else self._selecoes_clv_proximas()
        if not candidatas:
            return 0

        enriquecidas = self._enriquecer_com_cobertura(
            candidatas,
            fallback_individual_ausentes=True,
            max_fallback_individual=self.CLV_AUTO_MAX_FALLBACK,
        )
        resumo = self.previsoes.atualizar_estado_mercado(enriquecidas)
        fechos = int(resumo.get('fechos_capturados') or 0)
        self._registar_tentativa_clv(candidatas, "consulta_concluida", enriquecidas)
        if fechos:
            logging.info('CLV_AUTO | %s closing line(s) capturada(s)', fechos)
        return fechos

    def _registar_tentativa_clv(self, candidatas, estado, enriquecidas=None):
        """Telemetria local: uma falha de auditoria nunca impede o CLV."""
        try:
            from clv_tentativas import DiarioTentativasCLV
            diario = DiarioTentativasCLV.para_previsoes(self.previsoes)
            if diario is not None:
                diario.registar(self.previsoes, candidatas, estado, enriquecidas)
        except (OSError, RuntimeError, ValueError, TypeError, KeyError):
            logging.warning('CLV_AUDITORIA | diario indisponivel; captura oficial intacta')

    def _contexto_odds(self, operacao):
        contexto = getattr(self.odds, "contexto_operacao", None)
        return contexto(operacao) if callable(contexto) else nullcontext()

    def _quota_permite_captura(self, operacao, reserva=0):
        """Reserva pedidos para CLV oficial; falha em modo seguro na OddsPapi."""
        status_fn = getattr(self.odds, "status_conta", None)
        is_papi = getattr(self.odds, "provider", None) == "oddspapi"
        if callable(status_fn):
            try:
                status = status_fn()
                # A quota /account e autoritativa; o contador local orienta
                # apenas consumos nao prioritarios. CLV oficial sem limite diario.
                if is_papi and operacao in {"ODDS_AUTO", "CLV_TARDIO"}:
                    gestor = getattr(self.odds, "_quota_local", None)
                    if gestor is not None:
                        try:
                            if not gestor.permite_extra(status, operacao):
                                logging.info("%s | suspensa: orcamento diario/reserva CLV", operacao)
                                return False
                        except (OSError, RuntimeError, ValueError, TypeError):
                            logging.warning("%s | contador local indisponivel; reserva global mantida", operacao)
                restante = status.get("remaining") if isinstance(status, dict) else None
                if restante is None:
                    if is_papi:
                        logging.warning("%s | suspensa: quota nao verificavel", operacao)
                        return False
                elif int(restante) <= reserva:
                    logging.info(
                        "%s | suspensa: quota baixa (restam %s; reserva %s)",
                        operacao, restante, reserva,
                    )
                    return False
            except (requests.RequestException, RuntimeError, ValueError, TypeError) as exc:
                if is_papi:
                    # Apenas categoria/HTTP, nunca str(exc): pode incluir URL com apiKey.
                    codigo = OddsBetano._motivo_excecao(exc)
                    logging.warning(
                        "%s | suspensa: falha ao verificar quota (%s)", operacao, codigo
                    )
                    return False

        if str(getattr(self.odds, "ultimo_diagnostico_eventos", "") or "") == "odds_quota_esgotada":
            logging.info("%s | suspensa: quota OddsPapi esgotada", operacao)
            return False
        return True

    def _capturar_clv_se_devido(self):
        """Tenta fecho automático a partir dos últimos 30 min do jogo."""
        agora = time.monotonic()
        if agora < self._proxima_captura_clv:
            return 0

        candidatas = self._selecoes_clv_proximas()
        if not candidatas:
            return 0

        self._proxima_captura_clv = agora + self.CLV_AUTO_INTERVALO_SEG

        if not self._quota_permite_captura("CLV_AUTO"):
            self._registar_tentativa_clv(candidatas, "quota_nao_autorizou")
            return 0

        try:
            with self._contexto_odds("CLV_AUTO"):
                return self._capturar_clv_pendentes(candidatas)
        except (requests.RequestException, RuntimeError, ValueError, TypeError):
            self._registar_tentativa_clv(candidatas, "consulta_interrompida")
            logging.warning('CLV_AUTO | captura indisponível; tenta novamente mais tarde')
            return 0

    def _capturar_clv_tardio_se_devido(self):
        """Audita uma segunda cotação T-10m sem modificar fecho/gate oficiais."""
        agora = time.monotonic()
        if agora < self._proxima_captura_clv_tardio:
            return 0
        candidatas = self._selecoes_clv_proximas(tardio=True)
        if not candidatas:
            return 0

        self._proxima_captura_clv_tardio = agora + self.CLV_TARDIO_INTERVALO_SEG
        if not self._quota_permite_captura("CLV_TARDIO", self.CLV_TARDIO_RESERVA_CLV):
            return 0
        try:
            with self._contexto_odds("CLV_TARDIO"):
                atualizadas = self._enriquecer_com_cobertura(
                    candidatas,
                    fallback_individual_ausentes=True,
                    max_fallback_individual=self.CLV_TARDIO_MAX_FALLBACK,
                )
            capturadas = self.previsoes.registar_fecho_tardio(atualizadas)
            if capturadas:
                logging.info("CLV_TARDIO | %s segunda(s) cotação(ões) T-10m capturada(s)", capturadas)
            return capturadas
        except (requests.RequestException, RuntimeError, ValueError, TypeError):
            logging.warning("CLV_TARDIO | recolha indisponível; nova tentativa se ainda for pré-jogo")
            return 0

    def _executar_analise_auto_se_devida(self, agora=None):
        """Gerar snapshots matinais sem enviar os 20 jogos de uma só vez.

        A publicação OWNER é agora escalonada por jogo em T-150m, pela
        rotina independente PublicacaoFaseadaOwner (em main_competicoes).
        /analises_hoje continua disponível por pedido explícito.
        """
        def tarefa():
            antes = len(self.previsoes.dados.get("previsoes", []))
            self._executar_analise(tecnica=False)
            # Sem jogos porque ambas as fontes estão bloqueadas NÃO é uma
            # análise concluída. A agenda deve poder tentar novamente;
            # não escrever o marcador falso de sucesso diário.
            estado_fonte = getattr(getattr(self, "buscador", None), "estado", None)
            if estado_fonte in {"indisponível", "desativado"}:
                logging.warning(
                    "ANALISE_AUTO | fonte indisponível/desativada; "
                    "sem marcar sucesso nem criar previsões fictícias"
                )
                raise RuntimeError("Não existem fontes de jogos operacionais")
            self._guardar_lambda_auto()
            self._guardar_lambda_resultados_auto()
            depois = len(self.previsoes.dados.get("previsoes", []))
            logging.info("ANALISE_AUTO | %s novo(s) snapshot(s)", max(depois - antes, 0))

        return self._agenda_analise_diaria.executar_se_devido(tarefa, agora=agora)

    def _capturar_odds_se_devida(self):
        """Executa no máximo uma ronda a cada 2 horas para poupar quota."""
        agora = time.monotonic()
        if agora < self._proxima_captura_odds:
            return 0
        self._proxima_captura_odds = agora + self.ODDS_AUTO_INTERVALO_SEG
        if not self.odds.configurada:
            return 0

        if not self._quota_permite_captura("ODDS_AUTO", self.ODDS_AUTO_RESERVA_CLV):
            return 0
        try:
            with self._contexto_odds("ODDS_AUTO"):
                return self._capturar_odds_pendentes()
        except (requests.RequestException, RuntimeError, ValueError, TypeError):
            logging.warning('ODDS_AUTO | ronda automática indisponível; tenta novamente mais tarde')
            return 0

    def enviar_mensagem(self, chat_id, texto):
        for parte in self._dividir_texto(texto):
            self.api('sendMessage', {'chat_id': chat_id, 'text': parte})

    def processar_comando(self, chat_id, texto, user_id=None, update_id=None):
        comando, _, argumentos = texto.strip().partition(' ')
        if '@' in comando:
            comando, alvo = comando.split('@', 1)
            if self.username is None or alvo.lower() != self.username.lower():
                return
        if comando == '/id':
            self.enviar_mensagem(chat_id, f'ID utilizador: {user_id}\nID conversa: {chat_id}')
            return
        if not self.owner_id or not self.chat_id or chat_id != self.chat_id or user_id != self.owner_id:
            return
        try:
            if comando in ('/start', '/ajuda'):
                resposta = AJUDA
            elif comando == '/jogos':
                jogos = self._jogos_hoje_portugal()
                resposta = self.buscador.formatar_jogos(jogos)
            elif comando == '/analisa':
                resposta = self._executar_analise(tecnica=False)
            elif comando == '/analisa_full':
                resposta = self._executar_analise(tecnica=True)
            elif comando == '/analise_auto_status':
                resposta = self._agenda_analise_diaria.relatorio()
                estado_fonte = getattr(getattr(self, "buscador", None), "estado", None)
                if estado_fonte in {"indisponível", "desativado"}:
                    resposta += (
                        "\n⚠️ Fonte de jogos indisponível na última consulta: "
                        "a indicação histórica 'concluída' não prova que "
                        "tenham sido geradas previsões."
                    )
                    resposta += "\nℹ️ Usa /jogos para ver o diagnóstico HTTP atual."
            elif comando == '/analises_hoje':
                resposta = resumo_analises_hoje(self.previsoes.dados.get("previsoes", []))
            elif comando == '/lambda_guardar':
                from lambda_prospectivo_shadow import guardar_registos
                caminho = getattr(self.previsoes, "path", None)
                analises = getattr(self.analisador, "ultimas_analises_shadow", [])
                if not caminho:
                    resposta = "🧪 LAMBDA SHADOW: sem caminho persistente."
                elif not analises:
                    resposta = "🧪 LAMBDA SHADOW: sem análises em memória; executa /analisa primeiro."
                else:
                    destino = Path(caminho).with_name("lambda_prospectivo_shadow.jsonl")
                    try:
                        gravados = self._guardar_lambda_memoria()
                        resposta = (
                            f"🧪 LAMBDA SHADOW\nAnálises em memória: {len(analises)}\n"
                            f"Novos registos gravados: {gravados}\n"
                            f"Ficheiro existente: {destino.is_file()}\n"
                            "🔒 Apenas SHADOW; zero APIs, previsões oficiais intactas."
                        )
                    except (OSError, ValueError, TypeError, KeyError, OverflowError) as exc:
                        logging.exception("LAMBDA_SHADOW | gravacao manual falhou")
                        resposta = f"⚠️ LAMBDA SHADOW: falha de gravação ({type(exc).__name__})."
            elif comando == '/lambda_diagnostico':
                from lambda_prospectivo_shadow import criar_registo
                caminho = getattr(self.previsoes, "path", None)
                analises = getattr(self.analisador, "ultimas_analises_shadow", [])
                if not caminho:
                    resposta = "🧪 LAMBDA DIAGNÓSTICO\nSem caminho de histórico."
                else:
                    destino = Path(caminho).with_name("lambda_prospectivo_shadow.jsonl")
                    try:
                        existe = destino.is_file()
                        quantidade = sum(1 for _ in destino.open(encoding="utf-8")) if existe else 0
                        import json
                        teste = criar_registo(analises[0]) if analises else None
                        chaves_ficheiro = set()
                        ultima_captura = "sem registos"
                        if existe:
                            with destino.open(encoding="utf-8") as ficheiro:
                                for linha in ficheiro:
                                    try:
                                        registo = json.loads(linha)
                                        chaves_ficheiro.add(registo.get("chave"))
                                        data_captura = registo.get("capturado_em_utc")
                                        if data_captura and (ultima_captura == "sem registos" or data_captura > ultima_captura):
                                            ultima_captura = data_captura
                                    except (ValueError, TypeError, AttributeError):
                                        continue
                        validos_memoria = [reg for a in analises if (reg := criar_registo(a)) is not None]
                        por_gravar = sum(reg["chave"] not in chaves_ficheiro for reg in validos_memoria)
                        resposta = (
                            "🧪 LAMBDA DIAGNÓSTICO\n"
                            f"Análises em memória: {len(analises)}\n"
                            f"Snapshot válido: {teste is not None}\n"
                            f"Ficheiro existente: {existe}\n"
                            f"Linhas no ficheiro: {quantidade}\n"
                            f"Última captura UTC: {ultima_captura}\n"
                            f"Válidos em memória: {len(validos_memoria)}\n"
                            f"Por gravar (memória): {por_gravar}\n"
                            f"Diretório persistente: {destino.parent}\n"
                            "🔒 Apenas leitura, sem APIs."
                        )
                    except (OSError, ValueError, TypeError, KeyError) as exc:
                        resposta = f"🧪 LAMBDA DIAGNÓSTICO\nFalha: {type(exc).__name__}: {str(exc)[:120]}"
            elif comando == '/lambda_hoje':
                from lambda_hoje import validar_hoje
                caminho = getattr(self.previsoes, "path", None)
                resposta = (validar_hoje(
                    Path(caminho).with_name("lambda_prospectivo_shadow.jsonl")
                ) if caminho else "📭 Sem caminho persistente para Lambda Shadow.")
            elif comando == '/lambda_pendentes':
                from lambda_hoje import validar_pendentes
                caminho = getattr(self.previsoes, "path", None)
                resposta = (validar_pendentes(
                    Path(caminho).with_name("lambda_prospectivo_shadow.jsonl")
                ) if caminho else "📭 Sem caminho persistente para Lambda Shadow.")
            elif comando == '/lambda_prospectivo':
                from lambda_prospectivo_relatorio import relatorio_prospectivo
                caminho = getattr(self.previsoes, "path", None)
                resposta = (relatorio_prospectivo(
                    Path(caminho).with_name("lambda_prospectivo_shadow.jsonl"),
                    self.previsoes.dados,
                ) if caminho else "📭 Sem caminho persistente para Lambda Shadow.")
            elif comando == '/lambda_shadow':
                from lambda_counterfactual_shadow import relatorio_lambda_shadow
                resposta = relatorio_lambda_shadow(self.previsoes.dados)
            elif comando == '/vitorias_shadow':
                from vitorias_diagnostico_shadow import relatorio_vitorias_shadow
                resposta = relatorio_vitorias_shadow(self.previsoes.dados)
            elif comando == '/calibracao_mercados':
                from calibracao_mercados_shadow import relatorio_calibracao_mercados
                resposta = relatorio_calibracao_mercados(self.previsoes.dados)
            elif comando == '/calibracao_shadow':
                from calibracao_shadow import relatorio_calibracao_shadow
                resposta = relatorio_calibracao_shadow(self.previsoes.dados)
            elif comando == '/scout_modelo_auditoria':
                from scout_modelo_diagnostico import relatorio_scout_modelo
                resposta = relatorio_scout_modelo(self.previsoes.dados)
            elif comando == '/modelo_snapshot':
                from modelo_snapshot_shadow import diagnostico_snapshot
                resposta = diagnostico_snapshot(self.previsoes.dados, argumentos)
            elif comando == '/performance':
                liquidadas = self.previsoes.atualizar_pendentes()
                resposta = self.previsoes.relatorio()
                if liquidadas:
                    resposta = f'🔄 {liquidadas} previsão(ões) liquidada(s) agora.\n\n' + resposta
            elif comando == '/odds':
                if not self.odds.configurada:
                    resposta = (
                        'Odds Betano ainda não configuradas. '
                        'O /analisa funciona sem elas e indica odd justa e odd mínima.'
                    )
                elif argumentos.strip():
                    evento_id = argumentos.strip()
                    resposta = self.odds.formatar_odds(self.odds.odds_evento(evento_id))
                else:
                    resposta = self.odds.formatar_eventos(self.odds.eventos_hoje())
            elif comando == '/status':
                resposta = (
                    'Bot premium beta ativo.\n'
                    'Registo manual ativo.\n'
                    f'Jogos reais: {self.buscador.fonte or "ESPN principal + SofaScore fallback"}.\n'
                    'Data dos jogos: filtrada por hora de Portugal (Europe/Lisbon).\n'
                    f'Odds Betano: {self.odds.nome_fonte if self.odds.configurada else "opcionais / não configuradas"}.\n'
                    'Análise premium: ativa com histórico ESPN + modelo Poisson.\n'
                    'Apresentação: /analisa compacto + /analisa_full técnico.\n'
                    'Filtro: amostra mínima + qualidade dos dados + probabilidade conservadora + odd mínima alvo.\n'
                    'Auditoria de previsões: ativa e persistente em /data.\n'
                    'Captura automática de odds: ativa para previsões pendentes próximas do início.\n'
                    'ROI do modelo: calculado apenas nas previsões com odd real congelada.'
                )
            elif comando == '/resultados':
                resposta = self.gestor.gerar_relatorio()
            elif comando == '/add_aposta':
                partes = shlex.split(argumentos)
                if len(partes) != 4:
                    raise ValueError('Usa /add_aposta "Jogo" "Mercado" ODD VALOR')
                jogo, tipo, odd, stake = partes
                ident = self.gestor.adicionar_aposta({'jogo': jogo, 'tipo': tipo, 'odds': odd, 'stake': stake}, update_id)
                resposta = f'Aposta #{ident} registada. Consulta /resultados.'
            elif comando == '/score':
                partes = argumentos.split()
                if len(partes) != 2:
                    raise ValueError('Usa /score ID ganhou|perdeu|anulada ou /score ID 2-1.')
                ident, resultado = int(partes[0]), partes[1].lower()
                aposta = self.gestor.obter_aposta(ident)
                if aposta is None:
                    raise ValueError('Aposta não encontrada.')
                if re.fullmatch(r'\d{1,2}-\d{1,2}', resultado):
                    casa, fora = map(int, resultado.split('-'))
                    resultado = self.rastreador.analisar_aposta(aposta, {'status': 'finished', 'casa': casa, 'fora': fora})
                    if resultado is None:
                        raise ValueError('Mercado não suportado por marcador. Regista o resultado manualmente.')
                self.gestor.registar_resultado(ident, resultado)
                resposta = f'Aposta #{ident}: {resultado}.'
            else:
                resposta = 'Comando desconhecido. Usa /ajuda.'
        except (ValueError, KeyError, ArithmeticError, OSError):
            resposta = 'Não foi possível aceitar o comando. Verifica o formato em /ajuda, o ID e os dados disponíveis. O histórico não foi alterado.'
        self.enviar_mensagem(chat_id, resposta)

    def buscar_atualizacoes(self):
        self.username = self.api('getMe', {})['username']
        if self.api('getWebhookInfo', {}).get('url'):
            raise RuntimeError('Existe um webhook configurado. Resolver antes de usar polling.')
        while True:
            try:
                entregar = getattr(self, "_entregar_af_shadow", None)
                ocupado = getattr(self, "_af_shadow_ocupado", None)
                if callable(entregar):
                    entregar()
                updates = self.api('getUpdates', {
                    'offset': self.gestor.dados.get('ultimo_update', 0) + 1,
                    'timeout': 2 if callable(ocupado) and ocupado() else 30,
                    'allowed_updates': ['message'],
                })
                for update in updates:
                    msg = update.get('message', {})
                    texto = msg.get('text', '').strip()
                    if texto.startswith('/'):
                        self.processar_comando(
                            msg['chat']['id'],
                            texto,
                            msg.get('from', {}).get('id'),
                            update['update_id'],
                        )
                    elif texto:
                        menu = getattr(self, "processar_texto_menu", None)
                        if callable(menu) and isinstance(msg.get("chat"), dict) and msg["chat"].get("id") is not None:
                            menu(msg["chat"]["id"], texto, msg.get("from", {}).get("id"))
                    self.gestor.marcar_update(update['update_id'])
                if callable(entregar):
                    entregar()
                self._executar_analise_auto_se_devida()
                self._capturar_odds_se_devida()
                self._capturar_clv_se_devido()
                self._capturar_clv_tardio_se_devido()
                rotina = getattr(self, "_rotinas_diarias_se_devido", None)
                if callable(rotina):
                    rotina()
                # Monitor offsite independente: apenas apos polling bem-sucedido.
                heartbeat_externo = getattr(self, "_ping_externo_se_devido", None)
                if callable(heartbeat_externo):
                    heartbeat_externo()
            except (requests.RequestException, RuntimeError, ValueError):
                logging.warning('Falha na comunicação Telegram; nova tentativa em 5 segundos.')
                time.sleep(5)


def main():
    logging.basicConfig(level=logging.INFO)
    try:
        BotPremiumReal().buscar_atualizacoes()
    except Exception:
        logging.error('Arranque ou escrita interrompidos. Verifica configuração, histórico e permissões; detalhes omitidos para proteger credenciais.')
        raise SystemExit(1)


if __name__ == '__main__':
    main()
