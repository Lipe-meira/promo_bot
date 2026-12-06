# Checkpoint: Telegram pelo agente local e escolha de canais (06/12/2026)

**Objetivo:** conectar a conta do Telegram **no PC** (QR e senha de duas etapas lá, sessão protegida pelo Windows)
e, pelo painel, escolher por nome várias origens e um canal privado de teste como destino. Desenho, uso e limites em
[LOCAL_AGENT](../LOCAL_AGENT.md#telegram-conexão-e-escolha-de-canais).

**Branch:** `codex/telegram-connect-channels` (worktree `F:\projetos\promo_bot_tgconnect`), criada de
`a638b0b` (`origin/main`, merge do PR #21). Nenhum PR aberto cobria a tarefa quando começou (o #9 é a especificação
S1; o #22 continua Draft sem merge e não é trabalho pendente).

**Publicação em 06/12/2026:** branch publicada pelo proprietário. O GitHub confirmou o SHA
`352e27577dc71d262176c9360ade9c13700f190e` com os quatro commits da tarefa. A revisão segue no
[PR #23 (Draft)](https://github.com/Lipe-meira/promo_bot/pull/23). O estado do CI fica na aba Checks do PR.
Merge, deploy, migration em banco real e teste com a conta real do Telegram ainda dependem de autorização.

| Commit | Conteúdo |
| --- | --- |
| `c0e5254` | `feat(api)`: migration `0004`, estado do Telegram, lista de canais, rotas, limite de corpo próprio, `openapi.json` |
| `2e3b5d3` | `feat(agent)`: `telegram login/logout/status`, DPAPI, QR, monitor, porta Telethon, entrega da lista |
| `e4fa4bb` | `feat(web)`: seletor por nome, selo dos estados, cliente tipado, mensagens |

O commit `352e2757` fecha as lacunas de testes encontradas na validação local e inclui o primeiro checkpoint.
Consulte o PR para o SHA atual da branch.

## Decisões

- **Login iniciado no PC** (`promo-agent telegram login`), não pelo painel: é o que mantém QR, senha e sessão fora
  do navegador e da API. O painel só lê o estado e pede "Atualizar lista".
- **Protocolo:** o agente informa só uma palavra (`connected`, `disconnected`, `unreachable`) e, quando conectado,
  a lista (id, título, tipo, privado). Não existe campo para sessão, código, senha ou `api_hash`; a API recusa
  campos extras.
- **Nomes só enquanto conectado:** apagados quando o agente informa não conectado, no novo pareamento e na remoção;
  um agente mudo por mais de 12 s dá `agent_offline` e a API não devolve nomes. Isso foi uma escolha de privacidade:
  o título de um canal pode ser sensível.
- **Quatro estados distintos** no painel: Conectado ao Telegram, Telegram desconectado, Agente offline, Agente não
  pareado. Agente mudo nunca vira "Telegram desconectado".
- **Cadastro reaproveitado:** escolher pelo nome chama as mesmas rotas de `telegram-channels` que digitar o ID; a
  digitação manual continua, inclusive sem Telegram. Origens são gravadas uma a uma, parando na primeira recusa.
- **Permissão de publicação no destino: não verificada**, dito na tela e na API (`publish_permission:
  "not_verified"`). Aparecer na lista só prova que a conta do dono lê o canal.
- A falha ou lentidão do Telegram **não atrasa** iniciar/parar: o monitor roda em outra thread e a lista é entregue
  depois do comando do mesmo ciclo.

## Validação (dados sintéticos; Telegram simulado; sem serviços reais)

| Verificação | Resultado |
| --- | --- |
| `apps/api`: lock, `ruff format`, `ruff check`, `mypy`, `openapi --check` | limpos |
| `apps/api`: `pytest` sem banco | 291 passed |
| `apps/api`: `pytest -m postgres` (contêiner PostgreSQL descartável, migrations reais) | 172 passed |
| `apps/agent`: lock, `ruff format`, `ruff check`, `mypy` strict | limpos |
| `apps/agent`: `pytest` completo (processo de demonstração real, Job Object, DPAPI, API falsa em loopback) | 196 passed |
| `apps/web`: `check:api`, `tsc`, `vitest`, `next build` com valores sintéticos | limpos; 201 passed |
| Raiz: `uv lock --check --offline`, `ruff format --check`, `ruff check`, `mypy src` | limpos |
| Raiz: `pytest -m "not live and not browser"` | 1593 passed |

**Cenários pedidos, todos com Telegram simulado:** QR expirado (novo QR, até 6, depois desiste sem guardar nada);
senha de duas etapas (digitada no PC, 3 tentativas, nada guardado se errar); agente offline (API e painel: sem nomes,
atualização recusada, selo "Agente offline"); isolamento entre workspaces (API com Alice e Bob: leitura, pedido de
atualização, escrita pelo token e desconexão de um não afetam o outro; painel idem). O processo de demonstração
inofensivo é o do teste `test_telegram_integration.py`, que usa o `Supervisor` real com ele junto da sessão cifrada
em DPAPI e do Telegram simulado, e confere que **nenhum segredo chega à API**.

**Mutações** (cada barreira desligada deve derrubar um teste; rodadas com um harness temporário, não versionado):

- API, 15 mutantes: membership da leitura, nomes sem conexão, agente mudo, atualização sem Telegram ou com agente
  offline, TTL do pedido, nomes mantidos após desconexão, escrita sem conexão, substituição que acumula, nomes após
  novo pareamento e após remoção, pedido a agente que se despede, ordenação, estado de agente mudo, limite de corpo.
  Um sobreviveu (pedido de atualização entregue a um agente que está se despedindo); ganhou teste e passou a morrer.
- Agente, 10 mutantes: lista enviada sem conexão, tentativas de senha e de QR ilimitadas, sessão salva sem sucesso,
  lista antes do comando, lista recusada reenviada, conta recusada retentada, substituição sem confirmação, pedido
  sem a API pedir, `"yes"` como pedido. **Quatro sobreviveram**: os testes dos limites usavam as próprias constantes
  (circulares) e dois comportamentos não tinham teste. Trocados por números literais e dois testes novos.
- Painel, 13 mutantes: lista antiga após falha de leitura, selo de agente mudo, limite de origens, continuar após
  recusa, origem repetida, origem como destino, permissão "verificada", atualizar sem Telegram, resposta antiga
  sobrescrevendo nova, escolha que ignora o já cadastrado, filtro sem acento, leitura com página oculta. Cinco
  sobreviveram; uma era ramo morto (removido), as outras ganharam teste. Todos os que restaram morrem.
- Um erro meu na primeira rodada da API (testes de Postgres desselecionados pelo `-m` padrão) fez todos
  "sobreviverem"; foi percebido pelo "60 deselected" e a rodada refeita. O resultado válido é o descrito acima.

**TDD:** testes escritos antes do código no painel (22 falhando antes do componente). Na API e no agente os testes
acompanharam o código; o renderizador de QR teve mutação própria. Isso não é TDD estrito e fica registrado.

## Raiz

`pytest -m "not live and not browser"`: **1593 passed**, 5 deselected, 6 warnings (11 min 25 s), sem banco nem
credencial reais. `git diff --check` limpo (só os avisos de fim de linha LF/CRLF do Git no Windows). Nada de
`src/promo_bot` foi alterado nesta tarefa; a suíte raiz foi rodada por ser a referência do projeto.

## Não executado

- **Teste com conta real do Telegram** (QR, senha, lista de diálogos, `FloodWait`, a sessão aparecendo como
  dispositivo no celular): proibido nesta etapa. O Telethon está atrás de uma interface (`TelegramPort`) e o
  adaptador é testado só com um cliente falso; o comportamento real do `qr_login`, de `iter_dialogs` e dos limites
  da conta **não foi observado**.
- API real + PostgreSQL + agente real + painel juntos num único roteiro. Cada metade foi validada contra a outra
  por contrato (`apps/agent/tests/test_contract.py` e o `openapi.json` gerado), mas não houve o roteiro completo
  como na tarefa do agente local.
- Navegador real com Clerk; deploy; migration `0004` no Neon; instalação do agente novo no PC do dono.

## Riscos e pendências

- **Privacidade:** o servidor passa a guardar nomes de canais (apagados conforme acima). Confirmar com o dono
  antes do deploy que isso é aceitável; a alternativa é guardar só IDs e mostrar nomes sem persistir.
- A conta precisa de `api_id`/`api_hash` próprios (my.telegram.org). Contas novas ou com automação podem sofrer
  limites do Telegram; não avaliado.
- A sessão do agente aparece como um dispositivo a mais no celular. Outra sessão no mesmo número convive com a do
  bot; o efeito de duas sessões simultâneas não foi observado.
- Mais de 500 canais: só os 500 primeiros (por atividade). Windows apenas. Chamadas a cada 3 s continuam
  mantendo a API acordada (ver [LOCAL_AGENT](../LOCAL_AGENT.md#limites)).
- Antes do deploy: ordem `0004` → API → web → agente novo; a API antiga funciona com o banco novo, e um agente
  antigo aparece como "Telegram desconectado".

**Próximo passo:** concluir a revisão e conferir o CI do PR #23. Depois, confirmar com o proprietário
a política de retenção dos nomes dos canais e decidir a migration, o deploy e o primeiro teste real do piloto.
