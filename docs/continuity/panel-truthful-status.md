# Checkpoint: painel fiel ao estado real (T1, 07/12/2026)

**Objetivo:** primeira task do roadmap da auditoria de 07/12/2026. O Dashboard deixa de se contradizer
(Recursos e Operação diziam "Telegram indisponível / não conectado" enquanto o cartão do agente mostrava
"Conectado ao Telegram"), avisa que a API do piloto pode estar acordando e ganha um roteiro para conferir a
gravação da escolha de canais. Nada aqui liga o bot ao painel.

**Branch:** `codex/panel-truthful-status`, criada de `origin/main` em `a912b2a` (merge do PR #23). Nenhum PR
aberto cobria a tarefa (#22 e #9 continuam Draft e não são trabalho pendente desta frente).

**Publicação (07/12/2026):** branch publicada; último SHA confirmado no remoto antes deste registro:
`696c5b9290d6a0d7726cfc05d1c8ced2433a87a7`. Revisão no [PR #24 (Draft)](https://github.com/Lipe-meira/promo_bot/pull/24);
o estado do CI fica na aba Checks. Merge e deploy dependem de autorização.

## O que mudou

- **API** (`capabilities.py`, `schemas.py`, `app.py`, `local_agent.py`): `telegram_connection` e
  `channel_selection` passam a disponíveis (o código foi entregue no PR #23), com os limites no título. A linha
  Telegram de `/v1/workspaces/{id}/status` vem do agente pareado: `connected` (com o último sinal),
  `not_connected` (sem agente ou sem sessão no PC) ou `unknown` (agente mudo, ou Telegram sem resposta). Os
  estados `connected` e `unknown` são novos em `ComponentState` (contrato `openapi.json` regenerado).
  `operational` continua `false`: conta conectada não é bot em execução.
- **Painel:** rótulos dos novos estados; a seção Operação é relida a cada 15 s com a página visível (antes era
  lida uma vez); a mensagem de falta de resposta diz que o servidor pode estar acordando (cerca de 1 minuto no
  plano gratuito).
- **Docs:** [LOCAL_AGENT](../LOCAL_AGENT.md#conferir-a-escolha-de-canais-no-piloto) ganhou o roteiro manual de
  conferência da escolha de canais e a descrição da seção Operação.

Compatibilidade: o painel novo entende os três estados antigos, mas o painel antigo mostraria o rótulo vazio
para `connected` e `unknown`. Por isso, **ao contrário das tarefas anteriores, a ordem é web e depois API**.
Sem migration; o agente não muda.

## Correção de um achado da auditoria (cota do Neon)

A auditoria propôs "consultar a cada 3 s só com comando pendente ou painel aberto, e a cada 30 a 60 s no
restante". **Isso não economiza a cota:** o Neon só suspende o compute depois de cerca de 5 minutos sem
atividade, então qualquer consulta ao banco em intervalo menor mantém o compute ligado. Além disso o agente
limita o intervalo pedido pela API a 30 s (`apps/agent/src/promo_agent/client.py`), e `OFFLINE_AFTER` (12 s) e o
prazo de 30 s do `start` dependem do intervalo atual. Por isso este item **saiu da T1**. Opções para uma task
própria, a decidir com medição real de CU-h no console do Neon:

1. Presença do agente na memória da API (gravar `last_seen_at` só quando algo muda ou a cada vários minutos), com
   o comando pendente também servido da memória. Depende de uma única instância da API, como o limite de chamadas.
2. Aceitar o consumo enquanto o agente roda e desligá-lo quando não estiver em uso (operacional, sem código).
3. Plano pago do Neon (custo; exige autorização).

## Validação

Dados sintéticos; sem serviços reais.

| Verificação | Resultado |
| --- | --- |
| `apps/api`: `ruff format --check`, `ruff check`, `mypy`, `openapi.json` regenerado | limpos |
| `apps/api`: `pytest` sem banco | 301 passed (292 + 9 novos em `test_capabilities_offline.py`) |
| `apps/api`: `pytest -m postgres` (`scripts/test-postgres.ps1`, contêiner descartável, migrations reais) | 183 passed (177 + 6 novos: estados da linha Telegram e isolamento entre workspaces) |
| `apps/web`: `check:api`, `tsc`, `vitest` | limpos; 207 passed (1 novo) |
| Mutação manual: polling da seção Operação desligado | o teste novo do Dashboard falha (restaurado) |
| `git diff --check` | limpo |

`apps/agent` e o bot raiz não mudaram; suas suítes não foram repetidas (rodaram na auditoria do mesmo dia em
`a912b2a`: agente 205 passed, raiz 1586 passed + 7 skipped fora de checkout git). `next build` não foi
executado localmente.

## Não executado

Navegador real com Clerk, API implantada, deploy (exige autorização própria) e o roteiro manual de conferência
da escolha de canais, que é do dono.

## Próximo passo

Revisão do PR. Depois, com autorização: implantar API e web; o dono executa o roteiro de conferência. A T2 do
roadmap (perfil de execução e checagem no PC antes de iniciar) começa em branch própria.
