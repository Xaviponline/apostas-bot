# Plano de arquivo temporal — XG2 / AV2
08-12-2026 | Proposta de engenharia, não pré-registo de desempenho nem código instalado.

## Evidência e restrições
XG1: 18/18 FT bilaterais em seis ligas, sete pedidos. AV1: quatro jogos de uma liga, XI completos em T-16, três pedidos. São amostras pontuais. O relatório AV1 contou ausências indicadas, não lesões confirmadas. A data de um jogo histórico não é a data em que o seu xG foi disponibilizado pelo fornecedor. Não reconstruir previsões antigas com dados recolhidos hoje.

## Fase A — XG2: arquivo de xG observado
- Começar por seis ligas já testadas (39,40,140,135,94,78), alargando só após auditoria de cobertura. Amostra inicial fixa, não escolher ligas por resultado financeiro.
- Utilizar FT confirmados, sem prolongamento/penáltis, IDs API-Football e equipa/época/kickoff exatos. Lotes até 20 fixtures, sem fallback ilimitado. Preferir históricos já consultados quando disponíveis e comprovadamente completos; não alterar fontes do R3.
- Store SQLite exclusivamente experimental, append-only por observação, com fixture, liga, época, IDs casa/fora, kickoff, FT, xG bilateral, observado_em UTC, versão parser, identificador e hash da evidência, motivos de ausência/ambiguidade; separar timestamps do evento e da recolha. Revisões do fornecedor preservam a versão anterior; não substituir silenciosamente. Zero numérico válido é diferente de null.
- Captura inicial de histórico constitui bootstrap observado na data real, não prova disponibilidade em datas passadas. Para previsões futuras, apenas observações anteriores à captura da previsão, de jogos FT em dias anteriores, mesma liga/época. Sem preenchimento de xG faltante.
- Proposta de teto inicial: até 20 pedidos pagos/dia de recolha XG2, mais verificação gratuita /status, reserva AF existente e prioridade às rotinas R3/H. Não ativar recolha até implementação/testes, verificação do orçamento e estratégia de backups. Reutilizar worker AF serial, persistir claims e contabilizar chamadas inclusive falhas; não repetir ronda concluída. A meta de pedidos é proposta, não custo já autorizado ou capacidade garantida.
- Verificar cobertura bilateral por liga/época, duplicados, dados inválidos, atrasos, revisões e amostra por equipa, disponibilidade casa/fora. Separar ausência de jogo, falta de estatística e falha técnica. Reportar volume, consumo de quota e frescura antes de desenvolver modelo.

## Fase B — AV2: observação pré-jogo
- Manter janela pré-jogo separada da previsão matinal. Em R3 já congeladas, piloto limitado a duas janelas (aproximadamente T-60 e T-30..15), sem solicitar dados depois do kickoff e sem alterar mensagens ou odds originais.
- Guardar prova de observação real antes do kickoff, versão, fixture e identidade exatos, estado NS, XI individuais, disponibilidade indicada por jogador, equipa, tipo e motivo se presente; não publicar nomes sem necessidade. XI incompleto, campo ausente, resposta vazia ou dados contraditórios não significam equipa completa.
- Store experimental independente. Limites por dia e janela, batches, claims duráveis, sem repetir pedidos indiscriminadamente. Definir teto explícito na implementação, respeitando a quota e a prioridade do motor. Dados de jogador sujeitos à mesma gestão de backups e controlo de acesso.
- Medir quando chegam XI, cobertura bilateral, inconsistências (jogador indicado ausente e titular), revisões e diferença entre janelas. Não atribuir a mesma importância a todos os jogadores. Para qualquer candidato posterior, medir importância com minutos/participação e informação disponíveis antes do jogo; não penalizar automaticamente contagem bruta de ausências.

## Fase C — avaliação matemática, só após evidência
1. Comparar candidato de golos/xG com R3/W1/CW1 no mesmo conjunto de jogos e mercados, sem seleção nova nem retroatividade. Definir antes do início pesos, cortes, fallback, mínimos por liga/equipa, período de inclusão, métrica primária, tratamento de faltas e critérios de avaliação. Uma opção de estudo é estimar intensidades de golos usando xG a favor/contra ajustado à força adversária e recência; não assumir que xG é superior nem escolher pesos com base no holdout.
2. Separar eventual candidato de disponibilidade tardia do candidato matinal. Comparar previsões disponíveis no mesmo instante e preservar as originais. Avaliar o efeito incremental e cobertura, não apenas desempenho da amostra com dados completos.
3. Brier, LogLoss, calibração, resultados pareados e incerteza por dia/liga. Não inferir vantagem financeira de melhoria probabilística. Não ajustar o histórico V1.2–V1.4, H1/HC, CW1, R3/R4, banca virtual ou CLV.
4. Antes de qualquer promoção, definir novo gate prospetivo independente. Manter a V1.3 encerrada. Nenhuma decisão automática de aposta.

## Ordem e estado
- Confirmar primeira ronda real pós-#231 e integridade de R3/W1; não repetir ronda só para obter evidência.
- Implementar XG2 em PR separado, após confirmar interfaces e limites do worker, integridade e backup. AV2 é fase independente.
- Testes offline: captura temporal, timestamps e timezone, identidade, FT, zero/null, duplicados, conflito/revisão, limites, interrupção, leitura sem escrita nos stores oficiais, isolamento e permissões.
- CI, merge, Railway SUCCESS e verificação de runtime antes de declarar implementação concluída.
- Este ficheiro só define o plano; não ativa recolha automática, novas despesas, consultas API, candidatos ou agendamentos.
