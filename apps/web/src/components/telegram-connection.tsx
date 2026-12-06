import type { ReactNode } from "react";

import type { AgentStatus, TelegramConnection } from "@/lib/api/types";

interface Copy {
  label: string;
  on: boolean;
  hint: ReactNode;
}

const COPY: Record<TelegramConnection, Copy> = {
  connected: {
    label: "Conectado ao Telegram",
    on: true,
    hint: "A conta fica conectada só no seu PC; este painel não recebe sessão, código nem senha.",
  },
  disconnected: {
    label: "Telegram desconectado",
    on: false,
    hint: (
      <>
        No PC, execute <code>uv run promo-agent telegram login</code>. O QR e a senha de duas
        etapas aparecem no PC, nunca aqui, e a sessão fica guardada só nele.
      </>
    ),
  },
  unreachable: {
    label: "Telegram desconectado",
    on: false,
    hint: "O agente está conectado, mas o Telegram não responde agora; ele tenta de novo sozinho.",
  },
  agent_offline: {
    label: "Agente offline",
    on: false,
    hint: (
      <>
        No PC, execute <code>uv run promo-agent run</code>. Sem o agente conectado o estado do
        Telegram é desconhecido.
      </>
    ),
  },
  agent_not_paired: {
    label: "Agente não pareado",
    on: false,
    hint: "Pareie o agente no Dashboard (Agente local) para conectar o Telegram e ler os canais.",
  },
};

/**
 * What the panel says about the Telegram session on the owner's PC, from what the API answered.
 * An agent that is not answering is never described as "Telegram desconectado": nobody knows.
 */
export function connectionOfAgent(
  agent: AgentStatus | null,
  readFailed: boolean,
): TelegramConnection | null {
  if (agent === null) return null;
  if (!agent.paired) return "agent_not_paired";
  if (readFailed || !agent.connected) return "agent_offline";
  return agent.telegram_state === "unknown" ? "disconnected" : agent.telegram_state;
}

export function TelegramConnectionStatus({
  connection,
  showHint = true,
}: {
  connection: TelegramConnection;
  showHint?: boolean;
}) {
  const copy = COPY[connection];
  return (
    <div aria-live="polite">
      <p className={copy.on ? "badge badge-on" : "badge badge-off"}>{copy.label}</p>
      {showHint ? <p className="muted">{copy.hint}</p> : null}
    </div>
  );
}
