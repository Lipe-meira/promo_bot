import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it } from "vitest";

import { SessionGate } from "@/lib/session";
import { errorReply, FakeApi } from "@/test/fake-api";
import { navigation } from "@/test/navigation-mock";

import { LocalAgentCard } from "./local-agent-card";

let api: FakeApi;
let workspaceId: string;

beforeEach(() => {
  api = new FakeApi().install();
  navigation.pathname = "/dashboard";
  workspaceId = api.seedWorkspace("user_a", "Loja da Alice").id;
});

afterEach(() => setHidden(false));

function setHidden(hidden: boolean) {
  Object.defineProperty(document, "hidden", { configurable: true, get: () => hidden });
}

function card(pollMs = 20, timeoutMs?: number) {
  return render(
    <SessionGate>
      <LocalAgentCard workspaceId={workspaceId} pollMs={pollMs} timeoutMs={timeoutMs} />
    </SessionGate>,
  );
}

/** A request that arrives and is never answered. */
const never = () => new Promise<void>(() => {});

const start = () => screen.getByRole("button", { name: "Iniciar processo de teste" });
const stop = () => screen.getByRole("button", { name: "Parar processo de teste" });
const sent = () => api.calls.filter((call) => call.path.endsWith("/agent/commands"));

describe("local agent card", () => {
  it("offers pairing when there is no agent and shows the code with the PC commands", async () => {
    card();
    expect(await screen.findByText("Nenhum agente pareado neste workspace.")).toBeVisible();
    expect(screen.queryByRole("button", { name: "Iniciar processo de teste" })).toBeNull();

    await userEvent.click(screen.getByRole("button", { name: "Gerar código de pareamento" }));

    expect(await screen.findByText("ABCD-EFGH-JKMN")).toBeVisible();
    expect(screen.getByText("uv run promo-agent pair --api http://api.test")).toBeVisible();
    expect(screen.getByText("uv run promo-agent run")).toBeVisible();
    expect(screen.getByText(/uso único/)).toBeVisible();

    api.setAgent(workspaceId, { paired: true, connected: true, process_state: "stopped" });
    expect(await screen.findByText("Agente conectado")).toBeVisible();
    expect(screen.queryByText("ABCD-EFGH-JKMN")).toBeNull(); // used: no longer shown
  });

  it("says the agent is disconnected, the state unknown, and takes no command", async () => {
    api.setAgent(workspaceId, {
      paired: true,
      connected: false,
      process_state: "unknown",
      last_seen_at: "2026-11-25T12:00:00Z",
    });
    card();

    expect(await screen.findByText("Agente desconectado")).toBeVisible();
    expect(screen.getByText("desconhecido")).toBeVisible();
    expect(screen.getByText(/Último contato/)).toBeVisible();
    expect(start()).toBeDisabled();
    expect(stop()).toBeDisabled();
  });

  it("follows start and stop through to what the agent reports", async () => {
    api.setAgent(workspaceId, { paired: true, connected: true, process_state: "stopped" });
    card();
    expect(await screen.findByText("parado")).toBeVisible();
    expect(stop()).toBeDisabled();

    await userEvent.click(start());

    expect(await screen.findByText(/Iniciando/)).toBeVisible();
    expect(screen.getByText("parado")).toBeVisible(); // asking is not running
    expect(start()).toBeDisabled(); // no second request while one is pending

    api.setAgent(workspaceId, { process_state: "running", pending_action: null });
    expect(await screen.findByText("em execução")).toBeVisible();
    expect(screen.queryByText(/Iniciando/)).toBeNull();
    expect(start()).toBeDisabled();

    await userEvent.click(stop());
    expect(await screen.findByText(/Parando/)).toBeVisible();
    api.setAgent(workspaceId, { process_state: "stopped", pending_action: null });
    expect(await screen.findByText("parado")).toBeVisible();

    expect(sent().map((call) => call.body)).toEqual([{ action: "start" }, { action: "stop" }]);
  });

  it("sends one request for a double click", async () => {
    api.setAgent(workspaceId, { paired: true, connected: true, process_state: "stopped" });
    card(60_000);
    await screen.findByText("parado");
    api.delayMs = 30;

    await userEvent.dblClick(start());

    expect(await screen.findByText(/Iniciando/)).toBeVisible();
    expect(sent()).toHaveLength(1);
  });

  it("does not let an older poll undo the answer to a click", async () => {
    api.setAgent(workspaceId, { paired: true, connected: true, process_state: "stopped" });
    let release: () => void = () => {};
    const held = new Promise<void>((resolve) => {
      release = resolve;
    });
    let reads = 0;
    let heldAnswered = false;
    let staleAnswer: Promise<void> | null = null;
    api.beforeReply = async (request) => {
      if (request.method === "GET" && request.path.endsWith("/agent") && ++reads === 2) {
        staleAnswer = held;
        await held;
        heldAnswered = true;
      }
    };
    api.snapshotReads = true; // the held read answers with what was true when it arrived
    card(10);
    await screen.findByText("parado");
    await waitFor(() => expect(staleAnswer).not.toBeNull());

    await userEvent.click(start());
    expect(await screen.findByText(/Iniciando/)).toBeVisible();
    api.beforeReply = async (request) => {
      if (request.method === "GET") await new Promise(() => {}); // no newer poll from here on
    };
    expect(heldAnswered).toBe(false); // the older read is still in flight
    release();
    await waitFor(() => expect(heldAnswered).toBe(true));
    await new Promise((resolve) => setTimeout(resolve, 50));

    expect(screen.getByText(/Iniciando/)).toBeVisible();
  });

  it("does not present an old state as current when the API stops answering", async () => {
    api.setAgent(workspaceId, { paired: true, connected: true, process_state: "running" });
    card();
    expect(await screen.findByText("em execução")).toBeVisible();

    api.failPath = { match: /\/agent$/, reply: errorReply(503, "DATABASE_UNAVAILABLE") };

    expect(await screen.findByText(/Não foi possível atualizar o estado/)).toBeVisible();
    expect(screen.queryByText("em execução")).toBeNull();
    expect(screen.getByText("desconhecido")).toBeVisible();
    expect(stop()).toBeDisabled();

    api.failPath = null;
    expect(await screen.findByText("em execução")).toBeVisible();
  });

  it("does not keep an old state on screen when a read never answers", async () => {
    api.setAgent(workspaceId, { paired: true, connected: true, process_state: "running" });
    card(20, 50);
    expect(await screen.findByText("em execução")).toBeVisible();

    api.beforeReply = never;

    expect(await screen.findByText(/Não foi possível atualizar o estado/)).toBeVisible();
    // Silence is most often the pilot server waking up: the owner is told to wait, not to fix
    // a connection that works.
    expect(screen.getByRole("alert")).toHaveTextContent(/em repouso.*cerca de 1 minuto/);
    expect(screen.getByText("desconhecido")).toBeVisible();
    expect(stop()).toBeDisabled();

    api.beforeReply = null; // later reads are still made
    expect(await screen.findByText("em execução")).toBeVisible();
  });

  it("goes on reading the state when a command never answers", async () => {
    api.setAgent(workspaceId, { paired: true, connected: true, process_state: "stopped" });
    card(20, 50);
    await screen.findByText("parado");
    api.beforeReply = async (request) => {
      if (request.method === "POST") await never();
    };

    await userEvent.click(start());
    api.setAgent(workspaceId, { connected: false, process_state: "unknown" });

    expect(await screen.findByText("Agente desconectado")).toBeVisible();
    expect(screen.getByRole("alert")).toHaveTextContent("Não foi possível falar com o servidor");
  });

  /** Long enough for several polls of 20 ms. */
  const polls = () => new Promise((resolve) => setTimeout(resolve, 120));

  it("shows Parando and blocks both buttons until the agent confirms the stop", async () => {
    api.setAgent(workspaceId, { paired: true, connected: true, process_state: "running" });
    card();
    await screen.findByText("em execução");

    await userEvent.click(stop());

    expect(await screen.findByText("parando")).toBeVisible();
    expect(screen.getByText("Parando… aguardando o agente confirmar a saída.")).toBeVisible();
    expect(screen.queryByText("em execução")).toBeNull();
    expect(start()).toBeDisabled();
    expect(stop()).toBeDisabled();

    // The agent already reports "stopped" but has not confirmed the command: not "parado" yet.
    api.setAgent(workspaceId, { process_state: "stopped" });
    await polls();
    expect(screen.getByText("parando")).toBeVisible();
    expect(screen.queryByText("parado")).toBeNull();
    expect(start()).toBeDisabled();
    expect(stop()).toBeDisabled();

    api.setAgent(workspaceId, { pending_action: null }); // confirmed
    expect(await screen.findByText("parado")).toBeVisible();
    expect(screen.queryByText(/Parando/)).toBeNull();
    expect(start()).toBeEnabled();
    expect(stop()).toBeDisabled();
  });

  it("never says parado while the agent is out of touch during a stop", async () => {
    const stopping = {
      paired: true,
      connected: true,
      process_state: "running",
      pending_action: "stop",
    } as const;
    api.setAgent(workspaceId, stopping);
    card();
    expect(await screen.findByText("parando")).toBeVisible();

    // What the API answers for a silent agent.
    api.setAgent(workspaceId, { connected: false, process_state: "unknown", pending_action: null });
    expect(await screen.findByText("Agente desconectado")).toBeVisible();
    expect(screen.getByText("desconhecido")).toBeVisible();
    expect(screen.queryByText("parado")).toBeNull();
    expect(start()).toBeDisabled();
    expect(stop()).toBeDisabled();

    // And when the panel itself cannot reach the API.
    api.setAgent(workspaceId, stopping);
    expect(await screen.findByText("parando")).toBeVisible();
    api.failPath = { match: /\/agent$/, reply: errorReply(503, "DATABASE_UNAVAILABLE") };
    expect(await screen.findByText("Sem informação do agente")).toBeVisible();
    expect(screen.getByText("desconhecido")).toBeVisible();
    expect(screen.queryByText("parado")).toBeNull();

    api.failPath = null;
    expect(await screen.findByText("parando")).toBeVisible();
    api.setAgent(workspaceId, { process_state: "stopped", pending_action: null });
    expect(await screen.findByText("parado")).toBeVisible();
  });

  it("explains a start refused because a stop is under way", async () => {
    api.setAgent(workspaceId, { paired: true, connected: true, process_state: "stopped" });
    card(60_000);
    await screen.findByText("parado");
    api.setAgent(workspaceId, { pending_action: "stop" }); // asked elsewhere, not read yet

    await userEvent.click(start());

    expect(await screen.findByRole("alert")).toHaveTextContent("Há uma parada em andamento");
    expect(await screen.findByText("parando")).toBeVisible(); // reread at once
    expect(start()).toBeDisabled();
  });

  it("reports what happened to the process in plain Portuguese", async () => {
    api.setAgent(workspaceId, {
      paired: true,
      connected: true,
      process_state: "stopped",
      last_event: "exited",
    });
    card();
    expect(await screen.findByText(/terminou sozinho e não foi reiniciado/)).toBeVisible();

    api.setAgent(workspaceId, { last_event: "start_failed" });
    expect(await screen.findByText(/não conseguiu iniciar o processo/)).toBeVisible();
  });

  it("explains a refused command", async () => {
    api.setAgent(workspaceId, { paired: true, connected: true, process_state: "stopped" });
    card(60_000);
    await screen.findByText("parado");
    api.setAgent(workspaceId, { connected: false, process_state: "unknown" });

    await userEvent.click(start());

    expect(await screen.findByRole("alert")).toHaveTextContent("agente não está conectado");
    expect(await screen.findByText("Agente desconectado")).toBeVisible(); // reread at once
    expect(document.body).not.toHaveTextContent("server text that must never reach the screen");
  });

  it("removes the agent", async () => {
    api.setAgent(workspaceId, { paired: true, connected: true, process_state: "running" });
    card();
    await screen.findByText("em execução");

    await userEvent.click(screen.getByRole("button", { name: "Remover agente" }));

    expect(await screen.findByText("Nenhum agente pareado neste workspace.")).toBeVisible();
  });

  it("stops asking while the page is hidden", async () => {
    api.setAgent(workspaceId, { paired: true, connected: true, process_state: "stopped" });
    card(10);
    await screen.findByText("parado");

    setHidden(true);
    await new Promise((resolve) => setTimeout(resolve, 40));
    const before = api.calls.length;
    await new Promise((resolve) => setTimeout(resolve, 60));

    expect(api.calls.length).toBe(before);
  });

  describe("the Telegram connection on the agent's PC", () => {
    it.each([
      ["connected", "Conectado ao Telegram"],
      ["disconnected", "Telegram desconectado"],
      ["unreachable", "Telegram desconectado"],
      ["unknown", "Telegram desconectado"], // an older agent that never says
    ] as const)("shows %s as %s", async (telegram_state, label) => {
      api.setAgent(workspaceId, {
        paired: true,
        connected: true,
        process_state: "stopped",
        telegram_state,
      });
      card();

      expect(await screen.findByText(label)).toBeVisible();
    });

    it("tells where the QR and the password are asked when Telegram is disconnected", async () => {
      api.setAgent(workspaceId, {
        paired: true,
        connected: true,
        process_state: "stopped",
        telegram_state: "disconnected",
      });
      card();

      expect(await screen.findByText("uv run promo-agent telegram login")).toBeVisible();
      expect(screen.getByText(/QR e a senha de duas etapas aparecem no PC, nunca aqui/)).toBeVisible();
    });

    it("says nothing about Telegram when the agent itself is not answering", async () => {
      api.setAgent(workspaceId, {
        paired: true,
        connected: false,
        process_state: "unknown",
        telegram_state: "unknown",
      });
      card();

      expect(await screen.findByText("Agente desconectado")).toBeVisible();
      expect(screen.queryByText(/Telegram desconectado/)).toBeNull();
      expect(screen.queryByText("Conectado ao Telegram")).toBeNull();
    });

    it("stops claiming Telegram is connected when the state can no longer be read", async () => {
      api.setAgent(workspaceId, {
        paired: true,
        connected: true,
        process_state: "stopped",
        telegram_state: "connected",
      });
      card();
      expect(await screen.findByText("Conectado ao Telegram")).toBeVisible();

      api.failPath = { match: /\/agent$/, reply: errorReply(503, "DATABASE_UNAVAILABLE") };

      await waitFor(() => expect(screen.queryByText("Conectado ao Telegram")).toBeNull());
    });

    it("stops claiming Telegram is connected as soon as the agent goes silent", async () => {
      api.setAgent(workspaceId, {
        paired: true,
        connected: true,
        process_state: "stopped",
        telegram_state: "connected",
      });
      card();
      expect(await screen.findByText("Conectado ao Telegram")).toBeVisible();

      api.setAgent(workspaceId, { connected: false, process_state: "unknown", telegram_state: "unknown" });

      await waitFor(() => expect(screen.queryByText("Conectado ao Telegram")).toBeNull());
      expect(screen.getByText("Agente desconectado")).toBeVisible();
    });
  });
});
