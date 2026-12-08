# MEMÓRIA MESTRE — Apostas-bot

**Versão 1.0 | 08-12-2026 | Europe/Lisbon.** Documento vivo de continuidade. Âncora técnica verificada: main/deploy #231, commit `3d8e01f9465f46caab1060df8a9391025aa8599f`. Complemento: [índice integral de PRs #1–231](PR_HISTORY.md).

## 0. Como retomar numa nova conversa

1. Ler este ficheiro e o índice; confirmar branch main, PRs posteriores e último deploy de cada serviço relevante no Railway. Um commit/merge não prova execução bem-sucedida.
2. Ler o código, configuração não secreta e relatórios OWNER atuais relevantes à tarefa; não repetir diagnósticos já concluídos. Verificar datas, contagens, estados e fontes.
3. Respeitar os gates e registos imutáveis abaixo. Distinguir produção, shadow, estudo histórico e coorte prospetiva.
4. Próxima tarefa da âncora: comparação/consenso R3/W1 (#232 previsto), após verificar resultados reais da expansão #231. Não assumir critérios ou pesos ainda não pré-registados.
5. Atualizar este documento com decisões, resultados, limitações, PR, commit/deploy e próxima tarefa após cada marco. Manter um histórico aditivo; não substituir resultados passados por números novos.
6. O proprietário pediu em 08-12: «Avança com tudo só pares se eu tiver que fazer alguma coisa». Autonomia para trabalho autorizado e verificável; intervenção quando realmente necessária, nomeadamente conta, credenciais, configuração, custo/plano ou ação irreversível. Restrições históricas de não merge/deploy aplicavam-se às fases congeladas; não constituem autorização ilimitada para mudanças futuras. Esta revisão documental não autoriza deploy.

## 1. Objetivo e experiência do utilizador

Bot Telegram de análise de futebol pré-jogo, com ampla cobertura multiligas, estatística real, previsões fundamentadas, odds verificadas e relatórios simples em PT-PT. Pretende identificar oportunidades de valor sem forçar quantidade, idealmente várias por dia se existirem; não prometer lucro. Mercados: 1X2, dupla hipótese, totais e ambas marcam. Preferências iniciais do OWNER: evitar odds inferiores a 1,30 e interesse em favorito acima de 1,60; não confundir preferência com regras congeladas do motor. Betano PT é a referência de preço principal; Pinnacle é referência de mercado experimental, nunca substituição automática. Futuro Premium, múltiplas SHADOW, live/cantos: ideias antigas, sem promoção ou compromisso técnico atual.

Preferência de operação: análises diárias e avisos cerca de uma hora antes dos jogos; histórico de 20 análises legadas por dia e pedido anterior de entrega às 20h, não confundir com agendamento efetivo dos serviços. R3 pós-#231 tem teto de 12, não mínimo de 12 nem 12 apostas. Entrega individual e consulta no menu OWNER. Usar hora Europe/Lisbon, distinguir UTC/Portugal.

## 2. Infraestrutura, integridade e fontes

- Repositório: [Xaviponline/apostas-bot](https://github.com/Xaviponline/apostas-bot), branch de produção main. Railway projeto cheerful-prosperity. Serviços históricos: apostas-bot, research-lab, research-mlflow, sofascore-connectivity-test (confirmar existência/estado atual antes de operar). Telegram @ApostasIAbot.
- Volume persistente /data e stores dedicados. Não eliminar, editar manualmente, migrar ou reescrever bases, snapshots, históricos de clientes, apostas, odds congeladas ou coortes para corrigir aparência de resultados. Nunca exportar segredos, tokens, credenciais, IDs privados de utilizadores, dados de acesso ou ficheiros de clientes para documentação.
- Setembro: reparação de dados inventados, lucro/ROI incorretos, token exposto (substituído) e análise suspensa até fontes verificadas; 15 registos recuperados na altura. Origem [#1](https://github.com/Xaviponline/apostas-bot/pull/1). A falha histórica é regra de segurança permanente: não fabricar previsões, resultados, eventos, odds ou ligações entre fornecedores.
- Backups SHA-256, verificação de integridade, offsite cifrado/Healthchecks como trabalho anterior [#41–43](https://github.com/Xaviponline/apostas-bot/pull/41). #228 preserva 14 restore points, compressão lossless só de cópias históricas verificadas, gzip round-trip durável, sem apagar DB ativa; cópia do próprio dia intacta. Novas cópias SQLite usam online backup/quick_check incluindo WAL committed. Não há garantia de transação transversal entre stores ou snapshots retroativos. Confirmar saúde real dos backups, não inferir a partir do merge.
- Legacy ESPN principal e SofaScore fallback; indisponibilidade/falhas de calendário e históricos levaram à recuperação API-Football. CSV históricos 2026/27 explorados (#194–195). #196 impede falso sucesso diário quando fontes falham.
- #226 retira sondas ESPN obsoletas e desacopla matemática AF. #227 muda main_competicoes para modo experimental AF-primary por defeito; R3 já não aguarda falha legacy. LEGACY_AUTO_ENABLED=1 é rollback explícito, não ativar casualmente. Suspende automação ESPN/SofaScore, Scout e fontes alternativas antigas, preserva comandos manuais/read-only, estados e código histórico. Resultados ESPN pendentes não são fabricados nem migrados. Monitor/relatório R3 separados. Não afirmar que Champion legacy continua a gerar previsões automáticas.
- Deploy: confirmar SHA e serviço/ambiente; não usar Redeploy de versão antiga quando objetivo é instalar commit novo. Não criar serviços/alterar volumes/variáveis sem necessidade e autorização. Testes e CI antes de alterações de código, confirmação de runtime depois de deploy.

## 3. Evolução legada e gates imutáveis (setembro–novembro)

### V1.2 Champion e SEL1

V1.2 é a referência histórica congelada, Poisson baseado em históricos verificáveis. A fórmula exata, shrink, thresholds e seleção por mercado estão no código versionado; não reconstruir de memória nem ajustar retroativamente. Em 25-09: 97 previsões totais liquidadas, 54 certas/43 erradas (55,7%), Brier 0,2590; V1.2 isolada 14/27, Brier 0,2834, p média 66,1% vs real 51,9%, gap -14,3pp. Números são fotografia antiga, não estado atual.

SEL1: Top5 prospetivo, checkpoint 25 falhou; #21 pré-regista checkpoint final 40, sem optional stopping, ranking e seleção congelados. Se 40 falhar, não reabrir com resultados posteriores. Não presumir o resultado numérico do checkpoint 40 sem relatório original.

### V1.3 Comercial — encerrada, NÃO PASSOU

Fonte normativa [#25](https://github.com/Xaviponline/apostas-bot/pull/25), comando /v13_comercial. Início snapshot #207, 09-10-2026, antes de consultar as odds do dia. Regras: V1.2 rank #1–5, primeira odd confirmada >= mínima congelada, stake fixa 1u, primeiras 50 entradas elegíveis, >=20 dias, todas 50 liquidadas, ROI >0%, CLV médio >0% com >=40/50 amostras. Sem substituição, extensão, alteração de regras, reescrita ou promoção automática. V1.3 não é um modelo novo de probabilidades: gate comercial Top5+VALUE sobre V1.2.

Resultado final reportado 29-11:
- 237 Top5 monitorizadas; 50 entradas/50 liquidadas; 28 dias; 27 certas, 23 erradas; P/L -3,12u; ROI -6,2%; drawdown máximo 7,81u; sequência perdas 5.
- CLV 41/50; médio -0,1%; positivo 15/41. Gate não passou.
- Under3.5: 13 entradas, ROI -63,2%; Under2.5: 15, ROI -16%; alteração de odd >6h: 11, ROI +4,6%; 14 alertas risco. São segmentos exploratórios, sem causalidade/otimização retroativa.
- CLV histórico = odd entrada/odd fecho - 1; só com amostras válidas. A última alteração do preço não é a hora de observação nem prova de executabilidade; odd de entrada idêntica à amostra de fecho pode ter CLV zero e precisa de diagnóstico, não recálculo. #170 audita prova local por snapshot. Preservar campos oficiais mesmo quando o diagnóstico encontra fragilidade.

### Research Lab e Platt

[#27](https://github.com/Xaviponline/apostas-bot/pull/27): laboratório Champion/Challenger isolado, exportação sanitizada com hash, S3/volume, Optuna nested tuning, walk-forward OOS, MLflow, drift/PSI, meta-logit e Platt, bootstrap por dia e auditoria por mercado. Sem auto-promoção. /lab_export, /lab_status, /lab_drift, /lab_top5. Fotografia 09-10: 226 snapshots; Champion V1.2 n206 Brier .2517 gap -8,7pp; Top5 n69 .2327 gap -2,3pp; meta-logit OOS n47 .3384 (delta +.0794); Platt OOS n146 .2472 (delta -.0025, gap +0,5pp); drift ALTO.

[#77](https://github.com/Xaviponline/apostas-bot/pull/77) Platt prospetivo independente: fit único logistic C=1, seed fixa, >=80 V1.2 em >=10 dias, resultados disponíveis pelo menos 6h após kickoff; coeficientes/digest persistentes. Top5 realmente futuros; campos congelados, resultado após +3h e verificações de identidade. Primeiras 100 previsões, 100 liquidadas e >=20 dias; Brier emparelhado, bootstrap por dia, IC95, delta <=-.005 com limite superior <0 e menor gap absoluto. /lab_platt_prospectivo. Sem backfill nem promoção automática. Estado final não confirmado nesta revisão.

### V1.4 investigação (não promovida)

Plano em PR #113 ainda aberto; não fazer merge por rotina. #168 /v14_calibracao usa primeiras 20 previsões distintas por dia, V1.2, split por dias 70/30, treino >=150/>=15 dias, teste >=60/>=7 dias, correção global/mercado/liga limitada ±15pp e shrink; segmentos >=35/>=8 dias; Brier/LogLoss no mesmo período posterior. À época 842 liquidadas: 66% previstas vs 59% realizadas. Auditoria retrospectiva sem promoção.

- #177 /lambda_validacao: comparador 1X2 60/40, corte fixo 28-11-2026 00:00 Portugal, excluir 87 jogos exploratórios; >=200 finais e >=20 dias, bootstrap dia e dia×liga, captura pré-jogo, resultado ESPN independente.
- #181–182 /lambda_golos_nb: Poisson vs NB2 para total, alpha=.25 fixo, mesmos lambdas e shrink .80; primário Brier Under3.5; secundários U2.5/O2.5 correlacionados. #181 propôs corte 01-12, #182 aditamento pré-resultados para 30-11 às 09h (confirmar implementação exata antes de avaliar); >=200 e >=20 dias, append-only.
- #186 /lambda_regressao_futura: Poisson lambda 50/50 original e média da liga casa/fora, shrink .80, corte 01-12-2026 00h, >=200/20, primário U3.5, secundários U2.5/O2.5 e 1X2. Backtest exploratório n249/7 dias U3.5 Brier .2364 original, .2318 75/25, .2285 50/50; U2.5/O2.5 .2568 vs .2432. Escolha feita após ver histórico, não validação independente.
- Fotografia reportada de validação futura: 180 jogos, 97 finais; Under2.5 p média 47,8% vs 36,1% real (gap -11,8pp). Confirmar universo antes de associar a uma coorte específica.
- Preservar experiências Lambda, regressão, NB2, diagnóstico de força adversária, histórico ESPN e identidade (#135–188). Não misturar previsões de diferentes cortes nem derivar candidato ausente depois do resultado. A desativação legacy pode interromper recolha antiga; reportar em vez de simular conclusão.

## 4. API-Football — investigação e cobertura (dezembro)

Plano PRO ativado 04-12: 7.500 pedidos/dia; confirmar quota real antes de chamadas. Testes manuais #189–204, IDs AF isolados de ESPN/OddsPapi. Universo manual de 200 ligas, não significa 200 ligas no motor diário. Relatórios 04–05/12: calendário futuro 1044–1052, 263 competições, 200/200 ligas válidas em ensaios, FT 24.216–25.105, candidatos aptos 802–905, 78–95 países, 191–192 ligas/épocas. Variação entre ensaios; não juntar contagens. Exclusões de qualidade (histórico curto/equipas sem amostra/janela) diferentes de erros técnicos.

- #201: /api_football_backtest_shadow, 12 ligas fixas, 2025, últimos 30% de dias locais por liga, histórico apenas anterior, modelo vs baseline suavizada da liga. FT 4253/teste 1289. Brier U2.5 .259 vs .248; U3.5 .213 vs .207; BTTS .258 vs .246; 1X2 .506 vs .494. Modelo não bateu baseline.
- #203: 2026, 12 ligas, split cronológico 40/30/30, amostra de teste 517, mesmos jogos A/B/C/D: U2.5 A .253 B .246 C/D .244; U3.5 B .229 C .228 D .230; BTTS B .249; 1X2 B .501.
- #204: 30 ligas, 5306 FT/teste1596, U2.5 B .243 D .245; U3.5 B .228 D .230; BTTS B .248; 1X2 B .501. E blend fixo após estudo; F Poisson ataque/defesa regularizado, G correção low-score Dixon-Coles-style fixa rho=-.08, não DC totalmente ajustado. A–G: consultar código para fórmula exata. Comandos /api_football_forca_shadow, /api_football_escala_shadow, /api_football_betano_shadow.
- #205–206 H1/HC: H combina B para U2.5/BTTS/O1.5, blend estilo D para U3.5 com coerência, F para 1X2; HC temperature scaling separado, parâmetros pré-coorte fixos e fallback. SQLite independente, opt-in OWNER, após 21h Lisbon para jogos NS de amanhã, captura real >=1h antes, sem resultados do próprio dia, FT apenas, void/expired separados. Máximo 39 chamadas lógicas fixtures/dia + reserva. Gate 1000 liquidados e 30 dias, teto 4000, sem promoção/odds. Falha diária sem replay; arquivo histórico pode ser revisto. Em 04–05/12: início 04-12, 22 ligas, 82 registos pendentes, 1 ronda completa; painel 20/20, divergência H/HC 2,56pp. Estado atual exige consulta.
- #207 M1 catálogo permanente; #208 B1 cobertura Betano; #209 B2 metadados filtrados e cache; #210 C1 tradução corrigida; #212–217 P1/P2 painel independente, A1/A2 hipóteses de aliases e F1 frescura. Não promover pistas one-side ou aliases sem contexto/prova.
- Cruzamento 05-12: AF 1052 vs OP 1180–1181; 86 exatos, 268 normalizados, 182 adicionais, 245 no universo 200, 785 não resolvidos, 357 pistas únicas. As pistas não são associações confirmadas. B1: 12 eventos, 3 ativo recente, sem seleções identificadas naquela auditoria. B2: /markets sportId=10 4814 linhas, OP categoria presente 268/268. Não extrapolar cobertura Betano de catálogo.

## 5. Motor diário vigente R2/R3/W1/R4 (SHADOW)

### R2/R3
[#218–219](https://github.com/Xaviponline/apostas-bot/pull/219): R2 base Poisson AF e filtros V1.2; R3 automático, hoje AF-primary (#227), ronda completa técnica antes de congelar, uma ronda bem-sucedida sem replay, slots 09/10/13/16/19 históricos do desenho inicial. SQLite af_r3_recovery_shadow.sqlite3, ID AF e identidade completa, captura real pré-jogo. Entregas privadas OWNER T-150..15min, supressão por duplicados oficiais, liquidação independente FT 90min >=3h depois, máximo 3 pedidos por datas/dia. Sem alteração de marcadores oficiais ou resultados ESPN. Telegram pode duplicar entrega após erro ambíguo; não prometer exactly-once.

[#231](https://github.com/Xaviponline/apostas-bot/pull/231) expansão: 30 ligas originais prioritárias, até 12 ligas/épocas domésticas sénior adicionais na capacidade disponível; lista fixa país/nome, metadados AF verificam ID/nome/país/época e resposta completa sem paginação. Total <=30 chamadas históricas, reserva 20; uma consulta metadata se quota. Novas ligas >=40 FT anteriores em 70 dias, >=8 jogos por equipa, W1 válido. Teto novo 12 análises/dia, sem mínimo; preserva linhas antigas e R2 manual. Proveniência expansion, falhas técnicas separadas. Não confundir com universo H1 ou 200 ligas manuais.

Última ronda reportada 08-12 antes #231: calendário 218, 15 elegíveis, 4/4 históricos, 15 jogos com dados, 10 passam filtros, 10/20 painel então, fixtures 5/31 reserva 20. Mercados: U3.5 5, vitória casa 2, vitória fora 1, U2.5 1, O2.5 1. R3 10 congeladas, W1 10/10, erros 0. Não declarar teste runtime da expansão concluído apenas pelo deploy.

### W1
[#225](https://github.com/Xaviponline/apostas-bot/pull/225) candidato fixo: arquivo AF mesma liga/época, meia-vida 45 dias até 180 dias, força ataque/defesa ajustada conjuntamente à qualidade adversária, regularização e médias casa/fora separadas. Exclui próprio dia de captura/futuro, outras ligas/épocas, duplicados e amostras insuficientes. Calculado uma vez por liga na ronda, sem HTTP extra; vetor companion persistido atomicamente só com novas entradas R3, não recalcular existentes. R3 base 70 dias e ranking inalterados. Brier/LogLoss emparelhados sobre subset selecionado R3, não seleção W1 independente nem prova de lucro. Parâmetros engenharia fixos, não ótimos validados.

### R4 e R4-N
[#220](https://github.com/Xaviponline/apostas-bot/pull/220) valida 9 mercados R3 por parser B2, ID AF e OP, equipas/competição, reconfirmação AF, kickoff dentro de 5 minutos, rótulo FT exato, Betano PT e seleção ativos, last-change não futuro <=60min. Uma observação inicial imutável por fixture (af_r4_quotes_shadow.sqlite3), batch <=4, claim antes do pedido, sem retry após claim, limite diário original 20 sujeito ao novo teto R3. No envio, observação <=10min e last-change <=60min. Margem teórica p*odd-1 >=5%, sem afirmar preço confirmado no site. Sem VALUE se indisponível/stale/ambígua; R3 envia análise experimental mesmo sem R4. Reserva CLV 50 e transporte serial; respeitar cache TTL e limites P2.
[#221, #229](https://github.com/Xaviponline/apostas-bot/pull/229): nomenclatura contextual e nova evidência histórica exige nomes ordenados controlados, IDs únicos, contexto/categoria, kickoff <=5min, >=6 pares M1 distintos sem conflito em >=3 datas anteriores e >=2 âncoras nomes exatos. Sem aliases adivinhados, sem mexer B2 legado, sem price calls extras para falhas, motivos precisos no menu OWNER.
[#224](https://github.com/Xaviponline/apostas-bot/pull/224) R4-N: DB separada, uma segunda observação T-60..T-30 apenas fixture R3 já entregue, mesma identidade/seleção, claims duráveis, batch <=2, teto diário original 20, prioridade envio inicial/CLV oficial; sem consulta adicional se stream oficial recuperar. Banca virtual: 1u simulada só das observações near prospetivas com margem teórica >=5%; P/L/ROI hipotéticos e movimento primeiro/segundo preço, não CLV de fecho. Sem apostar dinheiro, sem reescrever primeira quote, sem promover comercialmente.
[#230](https://github.com/Xaviponline/apostas-bot/pull/230) Pinnacle: extrai booleano/unknown de membership futebol/Pinnacle na subscrição existente, sem pedido /account extra e sem segredos. No máximo 1 pedido lógico /odds extra/dia em janela near, após quote Betano válida, só se conta indicar entitlement e quota permitir. Mercado FT completo e ativo, preço fresco, identidade exata, overround plausível; probabilidade referência proporcional no-vig = (1/odd_i)/sum(1/odd_j). Evidência independente, não sinal financeiro, CLV ou substituição Betano. Acesso Pinnacle futebol não confirmado no último relato; não comprar ou mudar plano sem autorização.

## 6. Odds e controlo de custos — lições permanentes

OddsPapi Betano PT, plano/quota atual a confirmar (histórico setembro 331/250; não assumir esse plano hoje). /odds_status, /odds-by-tournaments, cache de fixtures, polling reduzido, suspensão ao esgotar quota, reservas CLV, HTTP400 bisseção limitada, não consultas ilimitadas. Auditorias anteriores #16–20, #26, #32–42, #52–54, #61–71, #80–112, #114–134, #151–153, #169–170.
- Mercado/linha/seleção/período mainLine/handicap/marketType e timestamp exatos. Rejeitar U19/sénior, hora errada, categoria errada, mercado suspenso/inativo, linhas contraditórias, aliases vagos, eventos duplicados, preço inválido/stale e ausência de evidência. Distinguir ausência de evento, bloco bookmaker, catálogo incompleto, mercado/linha/seleção ausente.
- Não confundir odd observada com preço disponível/executável no site; confirmação histórica não é confirmação atual. Não inventar CLV, preencher fecho ausente, tratar mudança de preço como observação, reutilizar odds antigas para VALUE.
- The Odds API e SCOUT multicasa: estudos independentes, não substituir Betano silenciosamente. Diagnóstico antigo 26-10: 323 mercado/catálogo indeterminado, 113 evento, 96 bloco Betano, 57 fixture omitido, 19 linha/seleção, 2 proteção juvenil, 133 com odd; não assumir que causas estão provadas.
- Não expor credenciais nos logs; usar comandos locais/read-only primeiro. Sem novas subscrições/custos sem autorização. Respeitar quotas atuais de AF e OP e limites por operação.

## 7. Telegram e operação

Comandos históricos de diagnóstico (verificar código/menu atual): /id, /add_aposta, /analisa, /analisa_full, /performance, /picks, /v13_comercial, /v13_robustez, /estudo_jogo, /odds_status, /odds_falhas, /odds_investigar, /odds_nomes, /odds_confronto, /consistencia, /confianca_modelo, /lab_export, /lab_status, /lab_drift, /lab_top5, /lab_platt_prospectivo, /v14_calibracao, /lambda_validacao, /lambda_golos_nb, /lambda_regressao_futura, /api_football_motor_shadow, /api_football_backtest_shadow, /api_football_lacunas_shadow, /api_football_forca_shadow, /api_football_escala_shadow, /api_football_betano_shadow.
[#222–223](https://github.com/Xaviponline/apostas-bot/pull/223): teclado persistente e menu OWNER privado, vistas congeladas R3/R4, feedback explícito. Banca virtual R4-N; relatórios matinais e avisos de pré-jogo claros; separar resultados oficiais de experimentais e não enviar paper como apostas reais. Não confundir permissões Premium e OWNER. Comandos legados podem permanecer só leitura após #227.

## 8. Ponto de retoma confirmado, roadmap e não objetivos

Em 08-12 GitHub confirmou #228–231 merged. Railway projeto cheerful-prosperity: dois deployments SUCCESS do mesmo commit #231, criados às 13:47:44 UTC. PR #232 retornou 404 na consulta anterior; não há prova de PR criado. O plano recuperado da última conversa (08-12 13:27) é:
1. #229 identidade odds — instalado.
2. #230 Pinnacle — instalado; entitlement por confirmar.
3. #231 cobertura — instalado; validar ronda futura, contagens, razão de exclusões, W1, quotas e odds sem replay artificial.
4. #232 avaliar divergência R3/W1 e consenso em SHADOW. Pré-registar protocolo antes dos resultados: comparar no mesmo conjunto congelado, diferenças por mercado/liga, calibração/Brier/LogLoss, cobertura, não impor pesos/thresholds escolhidos após observar desfechos; se insuficiente, manter exploratório. Critérios quantitativos e implementação ainda por definir; não inferir rentabilidade. Preservar R3/W1 originais, R4 e banca virtual.
5. #233 estudar xG: verificar cobertura real por liga, disponibilidade temporal, proveniência e custo antes de desenhar candidato. Não usar xG posterior ao kickoff para previsão anterior.
6. #234 estudar lesões/escalações: cobertura e disponibilidade pré-jogo, identidade, custo/quota e risco de missingness; não incorporar automaticamente.
7. Continuar H1/HC e experiências já pré-registadas onde existam dados legítimos; avaliar resultados na mesma amostra, medir incerteza, nunca auto-promover. Resolver odds reais/frescura/identidade antes de qualquer gate comercial novo.
8. Se evidência justificar, desenhar gate prospetivo separado com critérios fixos, sem reabrir V1.3. Não prometer retorno, não forçar picks, não apostar automaticamente.

Os números #232–234 são a ordem prevista do plano, não PRs existentes; se GitHub atribuir outros números, atualizar referência, preservar a sequência lógica. Não iniciar investigação nova nesta revisão documental.

## 9. Lacunas e governança da memória

- Este documento sintetiza o contexto histórico recuperável e metadados selecionados do GitHub. Não é uma transcrição integral de todos os chats, nem auditoria linha a linha de todos os 231 PRs, fórmulas ou dados runtime.
- [PR_HISTORY.md](PR_HISTORY.md) contém os 231 títulos, URLs e estados consultados, sem lacunas de numeração. Closed não implica merge. Nove antigos PRs estavam abertos: #2, #45–48, #50, #104, #107, #113. Não instalar em bloco; revisar duplicação/supersessão.
- Valores históricos provêm dos relatórios OWNER/conversas recuperados; alguns não foram reconferidos nas DBs. Para execução, o código/PR congelado e dados runtime verificados prevalecem sobre resumo. Assinalar discrepâncias e corrigir documentalmente sem mudar o histórico.
- Fórmulas exatas não descritas acima, resultados finais SEL1/Platt/Lambda/H1, cobertura Pinnacle, quota atual, backups, R4-N e saúde de serviços após deploy: consultar fontes antes de concluir. Não inventar.
- Documentação mantida em branch docs/project-memory para evitar merge/deploy involuntário e preservar #232 previsto. Não foi feita alteração de código nem chamada a fornecedores de jogos/odds para esta revisão.

## 10. Diário de continuidade

- 08-12-2026 — v1.0: retoma após troca de conversa; verificação GitHub/Railway #231; recolha de histórico setembro–dezembro; índice #1–231 e memória mestre em branch documental. Próximo: validar execução real #231 e preparar comparação/consenso #232 em SHADOW. Nenhuma promoção.

- 08-12-2026 — v1.1: verificámos novamente #231 instalado nos dois serviços Railway às 13:47 (mesmo SHA); a ronda prévia do dia já estava congelada, sem forçar replay. Logs pós-deploy incluem `PINNACLE_ACCOUNT | football_book_listed=no; coverage not verified`: não há evidência de entitlement futebol/Pinnacle, não fazer mais pedidos nem alterar plano. PR [#232](https://github.com/Xaviponline/apostas-bot/pull/232) criado às 16:38, head a1d02f4c5be9ab21e9a9b8abacd6ed60fd0bab8a, em espera de CI. Candidato **CW1-50** (nome distinto do C1 de tradução): média aritmética fixa das probabilidades R3 e W1 do mesmo mercado/ID/captura imutáveis. Janela de inclusão 09-12-2026 00h até 08-01-2027 00h (exclusivo), Lisbon; revisão a partir de 15-01, >=200 finais e >=20 dias, sem pares pendentes/finais inválidos; IC95 descritivo por bootstrap dia para deltas Brier. Relatório OWNER `/r3_consenso`, Brier/LogLoss, gap, divergências e segmentos, sem chamadas API/escrita na DB, backfill, seleção, odds, ROI/CLV, alterações à banca virtual ou promoção. Regra e janela fixadas antes da inclusão; candidato derivado de inputs congelados, não novo snapshot persistido. Implementação e testes propostos, não confirmar instalação antes de CI/merge/deploy. Próximo: confirmar CI do #232 e instalação; validar primeira ronda #231 posterior à expansão; #233 xG apenas estudo de cobertura/custo/temporalidade.

  - CI inicial #232 (run 48108552486): 1149 testes, 2 erros exclusivamente no INSERT dos dados de teste novos (15 placeholders/16 colunas). Corrigido no head `7e8327328d62029092b434acaf8d638d6eeea6ab`; aguarda nova CI. Sem merge ou deploy até confirmação.

  - CI corrigida (run 48108760840, head `7e8327328d62029092b434acaf8d638d6eeea6ab`) concluída com sucesso. PR #232 merged às 16:40 em `f2b362ac9eef98b513403401a9269bfc18429417`; Railway iniciou BUILDING nos dois serviços às 16:40:49. Ainda não confirmado runtime. Sem alteração de dados/previsões/odds e sem promoção. Próximo: verificar os dois deploys e a ronda real pós-#231; #233 estudo xG.

- 08-12-2026 — v1.2: às 19:04, #232 confirmado SUCCESS nos dois serviços Railway (commit f2b362ac9eef98b513403401a9269bfc18429417). Criado [#233 XG1](https://github.com/Xaviponline/apostas-bot/pull/233) (head b96532fe8917c167a50a6d1f5fd2eaecbfb39265), auditoria OWNER manual `/api_football_xg_shadow`, sem integração no modelo. Fonte oficial API-Football de 03-12-2026 mostra `expected_goals` em estatísticas; guia oficial permite até 20 IDs numa consulta se plano suportar. Amostra fixa seis ligas (39,40,140,135,94,78), época 2026, três FT recentes >=24h por liga, até sete chamadas fixtures e /status, reserva 20; lote único até 18 IDs; sem fallback ou novas subscrições. Identidade e FT exatos, xG bilateral, distinguir zero/null/ambíguo. Cobertura real e compatibilidade do plano ainda não comprovadas. PR aguarda CI; não declarar instalação ou executar automaticamente. A ronda pós-expansão #231 continua por confirmar. Próximo: validar CI/deploy e obter relatório XG1 privado; só depois desenhar eventual candidato sem leakage. #234 lesões/escalações pendente.

  - #233 CI run 48138226316: SUCCESS; merged em `15809672c488067bb8c20b8872d96491badc18a2`. Railway iniciou ambos os deploys (BUILDING na consulta). Ainda sem teste API real. Após confirmação de SUCCESS, executar uma vez `/api_football_xg_shadow` em chat privado OWNER e recolher o relatório; intervenção necessária por não haver execução de comandos Telegram disponível nesta conversa. Sem alterações aos modelos ou coortes.

- 08-12-2026 — v1.3: #233 confirmado SUCCESS nos dois serviços Railway (15809672c488067bb8c20b8872d96491badc18a2). OWNER executou `/api_football_xg_shadow` em privado: 18/18 FT com xG bilateral, 3/3 em cada liga 39,40,140,135,94,78; 7/7 pedidos fixtures, reserva inicial 20, tempo 5,3 s. Evidência direta do relatório partilhado pelo OWNER, não auditoria independente das respostas brutas. Confirma acesso xG nesta amostra com plano atual, não cobertura geral, disponibilidade histórica point-in-time ou melhoria preditiva. Próximo: cobertura pré-jogo de lesões/escalações (#234), e planeamento de arquivo xG prospetivo antes de testar candidato; sem mudar R3/W1/CW1 ou odds.
