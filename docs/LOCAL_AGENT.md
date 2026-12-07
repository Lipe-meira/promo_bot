# Agente local: iniciar e parar um processo no PC pelo painel

Primeira etapa do controle do bot pelo painel. O que se liga e desliga hoje é um **processo de teste que
não faz nada** (`promo_agent.harmless_process`: só espera a entrada fechar). O bot real não está ligado a
estes botões.

## Como funciona

```
Painel (navegador) ──Clerk──▶ API ◀──token do agente── promo-agent (seu PC, Windows) ──▶ 1 processo
```

- O agente **só faz conexões de saída** para a API (HTTPS; `http` apenas para `localhost`). Nada se conecta
  ao PC e nenhuma porta é aberta.
- A cada 3 s o agente informa o estado do processo (`running` ou `stopped`) e recebe no máximo um comando.
- Os únicos comandos são `start` e `stop`. O programa executado é fixo no código do agente: o servidor não
  envia caminho, argumentos nem configuração.
- Sem notícia do agente por 12 s, o painel mostra **Agente desconectado** e o processo como
  **desconhecido**. Um relatório antigo nunca é apresentado como estado atual.
- Se a própria API não responder ao painel em 10 s, ele também passa a **desconhecido** e continua
  tentando. Uma resposta HTTP cortada ou inválida conta para o agente como falta de contato.
- Com o agente desconectado a API recusa comandos (409): nada novo fica na fila para rodar mais tarde. Um
  `start` não concluído em 30 s é descartado. Um `stop` já pedido **não expira** (ver
  [Parar até a confirmação](#parar-até-a-confirmação)).

## Pareamento

1. No painel (**Dashboard → Agente local**), gere o código. Ele vale 10 minutos, uma vez, e um código
   novo anula o anterior.
2. No PC, na pasta `apps\agent`, execute o comando mostrado na tela e digite o código quando for pedido:

```powershell
uv run promo-agent pair --api https://<endereço-da-api>
```

3. Deixe o agente em execução (Ctrl+C pede ao processo que saia, espera e então encerra):

```powershell
uv run promo-agent run
```

Há **um agente por workspace**: parear de novo substitui o anterior, cujo token deixa de valer. **Remover
agente** no painel revoga o token; o agente para o processo e encerra. `promo-agent status` mostra o
pareamento deste PC e `promo-agent unpair` o apaga.

## Como o agente para o processo

1. Pede a saída fechando a entrada padrão do processo.
2. Espera o processo sair sozinho, continuando a informar `running` à API (o painel não perde o agente).
3. **Só depois de 60 s** encerra à força a árvore de processos. Repetir o pedido não reinicia o prazo.
4. O comando `stop` só é dado como concluído quando o processo saiu. Um `start` que chegue enquanto isso
   espera a saída; nunca há dois processos.

O mesmo vale quando o agente encerra (Ctrl+C) ou é removido no painel. Fechar a janela do agente, desligar
o Windows ou encerrá-lo pelo Gerenciador de Tarefas mata o processo na hora, sem essa espera.

## Parar até a confirmação

A parada pode demorar mais que qualquer prazo de comando, então ela só termina com a confirmação do agente.

| Situação, depois de clicar em Parar | O painel mostra |
| --- | --- |
| agente conectado, saída ainda não confirmada (mesmo após 30 s) | **parando**; Iniciar e Parar bloqueados |
| agente sem contato por 12 s, ou painel sem resposta da API | **desconhecido**, nunca "parado" |
| agente volta a falar | **parando** de novo; o mesmo `stop` é entregue outra vez |
| agente confirma que o processo saiu | **parado**; Iniciar liberado |

- A API só encerra um `stop` pendente com a confirmação, com a despedida do agente (enviada depois que o
  processo saiu), ou com **Remover agente** / **Parear outro PC**, que continuam disponíveis.
- Um `start` pedido durante a parada é recusado (409 `AGENT_STOPPING`).
- Se o agente perder a rede antes de receber o `stop`, ele o executa quando voltar, mesmo muito depois.
  Parar com atraso é preferível a deixar rodando; o `start` continua nunca sendo executado atrasado.
- Agentes anteriores funcionam sem atualização: o protocolo não mudou.

## Por que não surgem dois processos

| Situação | Barreira |
| --- | --- |
| Cliques repetidos | a API guarda um único comando pendente por workspace, com a linha travada; pedir o que já foi pedido, ou o que já é o estado, não cria comando |
| Comando entregue duas vezes | o agente não executa o mesmo número de comando outra vez |
| `start` com o processo vivo | o supervisor não cria outro |
| Dois agentes no mesmo PC | trava de arquivo: o segundo se recusa a rodar |
| Agente morto à força | o processo está num Job Object do Windows com `KILL_ON_JOB_CLOSE`: morre junto, com os filhos |
| Token copiado para outro PC | o arquivo é cifrado com DPAPI para o usuário do Windows que pareou |

Um processo que termina sozinho **não é reiniciado**; o painel avisa.

## Credenciais

- Telegram, AliExpress e demais credenciais do bot **ficam no PC**. O protocolo não tem campo para elas e a
  API recusa campos extras no relatório do agente.
- O único segredo novo é o token do agente: no PC, cifrado em `%LOCALAPPDATA%\PromoBotAgent\pairing.json`;
  no servidor, apenas o hash SHA-256. Do código de pareamento o servidor também guarda só o hash.
- O agente não segue redirecionamentos nem usa proxy do ambiente, para o token não ir a outro endereço.

## Telegram: conexão e escolha de canais

O agente também conecta a **conta do Telegram do dono, no PC**, e informa quais canais ela consegue ler. É
leitura apenas: nada é publicado, e o bot real continua sem ligação com os botões do painel.

```
promo-agent telegram login   ── QR e senha de duas etapas aparecem NO PC ──▶ sessão cifrada no PC
promo-agent run  ── estado do Telegram + lista de canais (só nomes) ──▶ API ──▶ painel
```

### Conectar (no PC)

- `uv run promo-agent telegram login` pede `api_id` e `api_hash` (de <https://my.telegram.org>, **por conta**;
  digitados, nunca como argumento), desenha o **QR no terminal** e, se houver, pede a **senha de duas etapas**
  sem eco. Um QR vence em poucos segundos: o comando desenha outro (até 6 vezes). A senha tem 3 tentativas.
- Depois de conectado, a sessão é guardada em `%LOCALAPPDATA%\PromoBotAgent\telegram.session`, **cifrada com
  DPAPI** para o usuário do Windows (mesmo mecanismo do token do agente). Só é gravada quando o login termina
  com sucesso; um login interrompido não deixa nada.
- QR, senha, `api_hash` e sessão **nunca saem do PC**: o relatório do agente não tem campo para eles (um teste
  confere que nenhum corpo enviado à API os contém) e os registros do agente só trazem o tipo do erro.
- A sessão aparece no celular em *Configurações → Dispositivos* como **"Promo Bot (agente local)"**.
  `promo-agent telegram logout` encerra a sessão lá e apaga o arquivo; `telegram status` só diz se há sessão
  guardada (não fala com o Telegram). Se o arquivo não puder ser aberto (outro usuário do Windows), o agente
  trata como desconectado e pede um novo login.
- O login pode ser feito com `promo-agent run` em andamento: o agente percebe o arquivo novo em até 30 s.
  Dois logins (ou um login e um logout) ao mesmo tempo são recusados.
- **Trocar de conta com o agente rodando:** ao perceber a sessão nova, o agente passa a avisar a API, em cada
  relatório (`chats_stale`), que os nomes guardados lá podem ser de outra conta, e a API os apaga na hora. O
  estado continua **Conectado ao Telegram**, porque a conta nova está conectada; o painel mostra "Aguardando a
  lista de canais da conta conectada no PC…" até a lista nova chegar, mesmo que o Telegram mande esperar
  (`FloodWait`) antes de listar. O aviso só para quando a API guarda uma lista lida da conta atual. O mesmo vale
  para um agente que acaba de iniciar: a conta pode ter mudado enquanto ele estava parado.

### O que o painel mostra

| Selo | Quando |
| --- | --- |
| **Conectado ao Telegram** | agente conectado e a conta respondeu na última verificação (a cada 30 s) |
| **Telegram desconectado** | agente conectado, mas sem sessão, sessão encerrada ou Telegram sem resposta (o texto distingue) |
| **Agente offline** | sem notícia do agente há 12 s: o estado do Telegram é **desconhecido**, nunca "desconectado" |
| **Agente não pareado** | nenhum agente neste workspace |

No Dashboard o estado do Telegram aparece no cartão do agente, só com o agente conectado. Em **Configurações →
Canais do Telegram** o seletor mostra o mesmo selo com a instrução do que fazer.

A seção **Operação** do Dashboard conta a mesma história, relida a cada 15 s com a página visível: Telegram
**Conectado** (com o último sinal do agente), **Não conectado** (sem agente pareado ou sem sessão no PC) ou
**Desconhecido** (agente sem contato, ou Telegram sem resposta na última verificação). "Conectado" é a sessão
**do agente**, somente leitura: o bot usa outra sessão e continua sem ligação com o painel, por isso a seção segue
dizendo **Nada em operação**. Em **Recursos**, a conexão no PC e a escolha de canais pelo nome aparecem como
disponíveis, com os limites no próprio título.

### Conferir a escolha de canais no piloto

Roteiro manual, sem publicar nada (o bot não lê essa escolha):

1. Com `promo-agent run` em execução e o selo **Conectado ao Telegram**, abra **Configurações → Canais do
   Telegram** e espere a lista (ou clique em **Atualizar lista**).
2. Marque uma origem e escolha o canal privado de teste como destino; clique em **Adicionar** e em **Usar como
   canal privado de teste**.
3. Recarregue a página (F5) e abra-a em outra aba: as mesmas origens e o mesmo destino devem aparecer como
   "origem cadastrada" e "destino cadastrado", com os IDs iguais aos da lista.
4. Pare o agente (Ctrl+C) e recarregue: os nomes somem (agente offline), mas origens e destino **continuam
   cadastrados** pelos IDs. Ao voltar o agente, os nomes reaparecem.
5. Remova uma origem e recarregue: ela não volta.

Se o passo 3 ou 4 falhar, anote a hora e o que a tela mostrou: a gravação usa as mesmas rotas de
`telegram-channels` do cadastro manual, cobertas pelos testes com PostgreSQL.

### Escolher canais pelo nome

- O agente lê os diálogos da conta, **só canais e supergrupos** (até 500; ids no formato do cadastro), e envia
  `PUT /v1/agent/telegram-chats`. A cada 10 min, ou quando o painel pede **Atualizar lista**.
- O painel lista por nome (com tipo, público/privado e o ID, para distinguir homônimos), filtra sem diferenciar
  maiúsculas e acentos, deixa marcar **várias origens** e **um** destino privado de teste. Origens são
  cadastradas uma a uma, parando na primeira recusa (o painel diz quantas entraram); o limite de 50 origens é
  respeitado antes de enviar. Nada ficou diferente no cadastro: escolher é a mesma gravação que digitar o ID, e
  a **digitação manual continua disponível**, inclusive com o Telegram desconectado.
- **A permissão de publicação no destino continua não verificada.** Aparecer na lista só prova que a conta do
  dono lê o canal, não que o bot publica nele. Um canal público escolhido como destino recebe um aviso, não uma
  proibição.

### O que o servidor guarda, e por quanto tempo

- Tabela `telegram_available_chats`: por workspace, id, **título** (nome do canal, que pode ser sensível),
  tipo e se é privado. Títulos são normalizados (NFC, sem controles nem marcadores bidirecionais, 64
  caracteres) e exibidos como texto, nunca como HTML.
- **Os nomes só existem enquanto o agente informa Telegram conectado.** São apagados quando ele informa
  desconectado, quando ele informa `chats_stale` (troca de conta, ver acima), no novo pareamento (outro PC pode
  ter outra conta) e ao remover o agente. Com o agente silencioso por mais de 12 s a API responde `agent_offline`
  e **não devolve nomes**, mesmo que ainda existam. `connected` com lista vazia e `refreshed_at` nulo significa
  "ainda não li"; só `refreshed_at` preenchido com lista vazia significa "a conta não tem canais".
- O agente só escreve na lista do **próprio workspace**: o token é o endereço, não há id de workspace no corpo.
  O painel só lê com sessão Clerk e participação no workspace (404 para o de outra pessoa).
- O pedido de atualização vale 5 min e só é aceito com agente conectado **e** Telegram conectado (409
  `AGENT_NOT_PAIRED`, `AGENT_OFFLINE` ou `TELEGRAM_NOT_CONNECTED`); nada fica esperando um PC desligado.
- O corpo de `PUT /v1/agent/telegram-chats` pode ter até 192 KiB; as demais rotas continuam em 16 KiB.

## Implantação (não executada; exige autorização própria)

A migration `0004` acrescenta `agents.telegram_state`, `chats_refresh_requested_at`, `chats_refreshed_at` e a
tabela `telegram_available_chats` (só colunas anuláveis e tabela nova: a API antiga continua funcionando com o
banco novo). Ordem: aplicar a `0004` no Neon, implantar a API, depois a web, e instalar o agente novo no PC
(`uv sync` traz `telethon` e `segno`). Um agente antigo não informa o estado do Telegram: o painel o mostra
como **Telegram desconectado**.

A migration `0003` cria `agents` e `agent_pairing_codes`. Como o `/readyz` compara a revisão do banco com a
do código, a ordem é: aplicar a `0003` no Neon (ver
[SAAS_BACKEND_RENDER_NEON](SAAS_BACKEND_RENDER_NEON.md)), implantar a API, implantar a web e então parear.

O `stop` sem prazo não tem migration nem exige atualizar o agente. Implante a API e depois a web: com o
painel novo e a API antiga, uma parada longa ainda volta a aparecer como "em execução" após 30 s.

## Limites

- Só Windows, em primeiro plano: não é serviço, não inicia com o sistema. Fechar a janela encerra tudo.
- Telegram: o login e a leitura de canais **não foram testados com uma conta real** (só com Telegram simulado
  e com o Telethon por trás de uma interface falsa). O desenho do QR, a senha de duas etapas e a lista de
  diálogos seguem a API documentada do Telethon 1.46; o primeiro teste real é uma etapa à parte, com
  autorização. Com `FloodWait` o agente informa "sem resposta" e tenta de novo, sem esperar dentro do
  Telegram. Mais de 500 canais: os 500 primeiros por ordem de atividade. A sessão do agente é separada da do
  bot e da de qualquer outro cliente.
- Um agente que continua conectado mas nunca confirma deixaria o painel em **parando**; a saída é **Remover
  agente** ou fechar o agente no PC.
- O painel pode levar até cerca de 12 s para perceber que um agente morreu sem se despedir.
- Enquanto o agente roda (ou o Dashboard está visível), há chamadas a cada 3 s: a API e o banco **não
  entram em repouso**. Confira a cota dos planos gratuitos do Render e do Neon antes de deixá-lo ligado
  continuamente.
- Sem contato com a API, o processo continua como estava; o painel não consegue pedir uma parada até a volta
  (uma já pedida é entregue na volta).
- O limite das rotas do agente é por processo da API (ver acima). Não substitui proteção de borda contra
  excesso de tráfego.

## Limite de chamadas do agente

`/v1/agent/pair` e `/v1/agent/sync` não usam sessão Clerk e têm limite próprio, conferido antes de qualquer
acesso ao banco. Acima dele a resposta é **429** (`RATE_LIMITED`) com `Retry-After` em segundos.

| Quem chama | Rajada | Depois | Contado por |
| --- | --- | --- | --- |
| Agente com token já aceito pelo banco | 30 | 1 por segundo | token |
| Pareamento | 5 | 1 a cada 12 s | endereço |
| `sync` com token desconhecido | 10 | 1 a cada 6 s | endereço |
| Teto somado dos dois últimos | 60 | 1 por segundo | processo |

- O ritmo normal (a cada 3 s, mais uma chamada após cada comando) fica bem abaixo do limite do agente, e
  chamadas de desconhecidos não consomem o limite de um agente já aceito.
- O agente espera o tempo pedido (nunca menos de 3 s), mantém pareamento, processo e resultado ainda não
  informado, e volta sozinho. Esperas acima de 12 s aparecem no painel como **desconectado**.
- Um pareamento recusado por limite **não consome o código**; o comando avisa quanto esperar.
- A contagem fica **na memória de um processo da API**: reinicia com ele e não seria compartilhada entre várias
  instâncias. Não há migration.
- **No Render**, o tratamento padrão do Uvicorn acredita no `X-Forwarded-For` escrito por quem chama: em
  25/11/2026 um endereço forjado apareceu no log como o do cliente. Assim o limite por endereço seria
  contornável, qualquer que fosse a configuração da API. Por isso o `startCommand` do `render.yaml` usa
  `--no-proxy-headers`: o cabeçalho é ignorado. Quem iniciar a API de outro modo atrás de um proxy precisa da
  mesma opção. Uma versão anterior deste texto afirmava, errado, que bastava o padrão da API.
- Com a opção, o endereço contado é o do proxy, então os desconhecidos **dividem o mesmo limite**: um excesso
  de terceiros pode atrasar um pareamento novo ou o primeiro reconhecimento do agente após a API reiniciar. Um
  agente já reconhecido não é afetado.
- `PROMO_API_TRUSTED_PROXY_HOPS` fica no padrão **0**. Acima disso a própria API passa a ler o
  `X-Forwarded-For`, mesmo com a opção acima. Só mude depois de verificar quantas entradas o Render acrescenta
  (**ainda não verificado**): um valor alto demais volta a permitir endereços inventados.

## Antes de ligar o bot real

O bot já tem [parada ordenada](ARCHITECTURE.md#parada-ordenada) e entende, com `--stop-on-stdin-eof`, o mesmo
pedido que o agente faz (fechar a entrada); o agente já espera 60 s antes de forçar. **Os botões do painel
continuam ligados só ao processo de teste.** Para ligar o bot ainda falta: escolha explícita da pasta,
configuração e modo (shadow) no PC; e um estado que diferencie "processo vivo" de "bot conectado".

Também: um agente substituído só para o processo quando volta a falar com a API. Se o PC antigo estiver sem
rede e outro for pareado e iniciado, haverá **dois processos, um em cada PC**. É inofensivo com o processo
de teste; com o bot real exigiria que o agente parasse sozinho após um tempo sem contato.
