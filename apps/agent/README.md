# promo-agent

Agente local do Promo Bot. Ver [docs/LOCAL_AGENT.md](../../docs/LOCAL_AGENT.md).

```powershell
uv run promo-agent pair --api <endereço>   # código mostrado no painel
uv run promo-agent run                     # atende iniciar/parar e informa o Telegram
uv run promo-agent telegram login          # QR e senha de duas etapas, neste PC
uv run promo-agent telegram status|logout
```

A sessão do Telegram fica cifrada neste PC (DPAPI) e nunca é enviada à API; o painel recebe apenas o estado
da conexão e os nomes dos canais que a conta lê.
