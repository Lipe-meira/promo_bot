import { act, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it } from "vitest";

import type { AvailableChat } from "@/lib/api/types";
import { SessionGate } from "@/lib/session";
import { clerk } from "@/test/clerk-mock";
import { errorReply, FakeApi } from "@/test/fake-api";
import { navigation } from "@/test/navigation-mock";

import { TelegramChannelsCard } from "./telegram-channels-card";

const OFFERS: AvailableChat = {
  chat_id: "-1001000000001",
  title: "Ofertas Tech",
  kind: "channel",
  private: false,
};
const HOUSE: AvailableChat = {
  chat_id: "-1001000000002",
  title: "Casa de testes",
  kind: "supergroup",
  private: true,
};
const ALPHA: AvailableChat = {
  chat_id: "-1001000000003",
  title: "Alfa Cupons",
  kind: "channel",
  private: true,
};
const MANUAL = "-1001000000777";

let api: FakeApi;
let workspaceId: string;

beforeEach(() => {
  api = new FakeApi().install();
  navigation.pathname = "/settings";
  workspaceId = api.seedWorkspace("user_a", "Loja da Alice").id;
});

afterEach(() => {
  Object.defineProperty(document, "hidden", { configurable: true, get: () => false });
});

function card(pollMs = 20) {
  return render(
    <SessionGate>
      <TelegramChannelsCard workspaceId={workspaceId} pollMs={pollMs} />
    </SessionGate>,
  );
}

function connected(chats: AvailableChat[] = [OFFERS, HOUSE, ALPHA]) {
  api.setAgent(workspaceId, {
    paired: true,
    connected: true,
    process_state: "stopped",
    telegram_state: "connected",
  });
  api.seedChats(workspaceId, chats);
}

const calls = (method: string, part: string) =>
  api.calls.filter((call) => call.method === method && call.path.includes(part));
/** The row of a channel in the list of what the account can read (not in the registry below). */
const row = (title: string) => {
  const list = screen.getByRole("list", { name: "Canais que a conta consegue ler" });
  return within(list).getByText(title).closest("li") as HTMLElement;
};
const listed = () => screen.findByRole("list", { name: "Canais que a conta consegue ler" });
const origin = (title: string) => screen.getByRole("checkbox", { name: `Origem: ${title}` });
const destination = (title: string) => screen.getByRole("radio", { name: `Destino: ${title}` });

describe("the three states of the Telegram connection", () => {
  it("without a paired agent says so and keeps the manual registry", async () => {
    card();

    expect(await screen.findByText("Agente não pareado")).toBeVisible();
    expect(screen.getByText(/Pareie o agente/)).toBeVisible();
    expect(screen.queryByRole("checkbox")).toBeNull();
    expect(screen.getByLabelText("ID do canal de origem")).toBeEnabled();
  });

  it("says Agente offline when the PC is silent, and lists nothing", async () => {
    api.setAgent(workspaceId, { paired: true, connected: false, telegram_state: "unknown" });
    card();

    expect(await screen.findByText("Agente offline")).toBeVisible();
    expect(screen.getByText(/promo-agent run/)).toBeVisible();
    expect(screen.queryByRole("checkbox")).toBeNull();
    expect(screen.getByRole("button", { name: "Atualizar lista" })).toBeDisabled();
  });

  it("says Telegram desconectado, and that the QR and the password are asked on the PC", async () => {
    api.setAgent(workspaceId, { paired: true, connected: true, telegram_state: "disconnected" });
    card();

    expect(await screen.findByText("Telegram desconectado")).toBeVisible();
    expect(screen.getByText(/promo-agent telegram login/)).toBeVisible();
    expect(screen.getByText(/QR e a senha de duas etapas aparecem no PC/)).toBeVisible();
    expect(screen.queryByRole("checkbox")).toBeNull();
    expect(screen.getByRole("button", { name: "Atualizar lista" })).toBeDisabled();
  });

  it("also says Telegram desconectado when it does not answer, and that the agent keeps trying", async () => {
    api.setAgent(workspaceId, { paired: true, connected: true, telegram_state: "unreachable" });
    card();

    expect(await screen.findByText("Telegram desconectado")).toBeVisible();
    expect(screen.getByText(/não responde agora/)).toBeVisible();
  });

  it("says Conectado ao Telegram and lists the channels by name", async () => {
    connected();
    card();

    expect(await screen.findByText("Conectado ao Telegram")).toBeVisible();
    for (const title of ["Ofertas Tech", "Casa de testes", "Alfa Cupons"]) {
      expect(screen.getByText(title)).toBeVisible();
    }
    expect(screen.getByText(HOUSE.chat_id)).toBeVisible(); // the id stays visible to tell namesakes apart
    const house = row("Casa de testes");
    expect(within(house).getByText("Supergrupo")).toBeVisible();
    expect(within(house).getByText("privado")).toBeVisible();
    const offers = row("Ofertas Tech");
    expect(within(offers).getByText("Canal")).toBeVisible();
    expect(within(offers).getByText("público")).toBeVisible();
  });

  it("follows the agent: connected, then offline, with no old list left on screen", async () => {
    connected();
    card();
    expect(await screen.findByText("Ofertas Tech")).toBeVisible();

    api.setAgent(workspaceId, { connected: false, telegram_state: "unknown" });

    expect(await screen.findByText("Agente offline")).toBeVisible();
    await waitFor(() => expect(screen.queryByText("Ofertas Tech")).toBeNull());
    expect(screen.queryByText("Conectado ao Telegram")).toBeNull();
  });
});

describe("a connected account whose list has not been read yet", () => {
  it("says it is waiting for the list, not that the account has no channels", async () => {
    api.setAgent(workspaceId, { paired: true, connected: true, telegram_state: "connected" });
    api.withdrawChats(workspaceId); // connected, nothing read: what the API says at that point
    card();

    expect(await screen.findByText("Conectado ao Telegram")).toBeVisible();
    expect(screen.getByText(/Aguardando a lista de canais da conta conectada no PC/)).toBeVisible();
    expect(screen.queryByText(/não participa de nenhum canal/)).toBeNull();
    expect(screen.queryByRole("list", { name: "Canais que a conta consegue ler" })).toBeNull();
  });

  it("still says so when an account really has no channels", async () => {
    api.setAgent(workspaceId, { paired: true, connected: true, telegram_state: "connected" });
    api.seedChats(workspaceId, []); // read, and empty
    card();

    expect(await screen.findByText(/não participa de nenhum canal/)).toBeVisible();
    expect(screen.queryByText(/Aguardando a lista de canais/)).toBeNull();
  });

  it("switching account: the old list leaves the screen at once and the new one takes its place", async () => {
    connected([OFFERS, HOUSE]);
    card();
    expect(await screen.findByText("Ofertas Tech")).toBeVisible();

    // The agent detected another account; the new account's channels are slow to come.
    api.withdrawChats(workspaceId);

    await waitFor(() => expect(screen.queryByText("Ofertas Tech")).toBeNull());
    expect(screen.queryByText("Casa de testes")).toBeNull();
    expect(screen.getByText("Conectado ao Telegram")).toBeVisible(); // the account is connected
    expect(screen.getByText(/Aguardando a lista de canais da conta conectada no PC/)).toBeVisible();
    expect(screen.queryByText(/não participa de nenhum canal/)).toBeNull();

    // Its data arrive: the panel lists channels again, those of the new account only.
    api.seedChats(workspaceId, [ALPHA]);

    expect(await screen.findByText("Alfa Cupons")).toBeVisible();
    expect(screen.queryByText("Ofertas Tech")).toBeNull();
    expect(screen.queryByText(/Aguardando a lista de canais/)).toBeNull();
  });

  it("shows a single waiting line, even when an update had been asked for", async () => {
    api.setAgent(workspaceId, { paired: true, connected: true, telegram_state: "connected" });
    api.seedChats(workspaceId, [OFFERS], true); // the owner had clicked "Atualizar lista"
    card();
    await listed();

    api.withdrawChats(workspaceId);

    expect(await screen.findByText(/Aguardando a lista de canais/)).toBeVisible();
    expect(screen.queryByText("Atualizando a lista no PC…")).toBeNull();
  });

  it("does not carry a channel chosen from the old account into the new list", async () => {
    connected([OFFERS, HOUSE]);
    card();
    await listed();
    await userEvent.click(origin("Ofertas Tech"));
    await userEvent.click(destination("Casa de testes"));
    expect(screen.getByRole("button", { name: "Adicionar 1 canal de origem" })).toBeEnabled();

    api.withdrawChats(workspaceId);
    await waitFor(() => expect(screen.queryByText("Ofertas Tech")).toBeNull());
    api.seedChats(workspaceId, [ALPHA]);
    await screen.findByText("Alfa Cupons");

    expect(screen.getByRole("button", { name: "Adicionar canais de origem" })).toBeDisabled();
    expect(
      screen.getByRole("button", { name: "Usar como canal privado de teste" }),
    ).toBeDisabled();
  });
});

describe("when the list can no longer be read", () => {
  it("takes the old list off the screen instead of leaving it beside a warning", async () => {
    connected();
    card();
    await listed();

    api.failPath = { match: /telegram-chats$/, reply: errorReply(503, "DATABASE_UNAVAILABLE") };

    expect(await screen.findByRole("alert")).toHaveTextContent("temporariamente indisponível");
    expect(screen.queryByText("Ofertas Tech")).toBeNull();
    expect(screen.queryByText("Conectado ao Telegram")).toBeNull();
  });
});

describe("choosing channels by name", () => {
  it("adds several sources at once, one registration each, and shows them as registered", async () => {
    connected();
    card();
    await listed();

    await userEvent.click(origin("Ofertas Tech"));
    await userEvent.click(origin("Alfa Cupons"));
    await userEvent.click(screen.getByRole("button", { name: "Adicionar 2 canais de origem" }));

    expect(await screen.findByText("2 canais de origem adicionados.")).toBeVisible();
    expect(calls("POST", "telegram-channels/sources").map((call) => call.body)).toEqual([
      { chat_id: OFFERS.chat_id },
      { chat_id: ALPHA.chat_id },
    ]);
    expect(api.channels.get(workspaceId)?.sources.map((source) => source.chat_id)).toEqual([
      OFFERS.chat_id,
      ALPHA.chat_id,
    ]);
    // registered ones are marked, cannot be picked again, and the selection starts over
    const offers = row("Ofertas Tech");
    expect(within(offers).getByText("origem cadastrada")).toBeVisible();
    expect(origin("Ofertas Tech")).toBeDisabled();
    expect(origin("Casa de testes")).not.toBeChecked();
    expect(screen.getByRole("button", { name: "Adicionar canais de origem" })).toBeDisabled();
  });

  it("offers nothing to add until something is chosen, and singular for one", async () => {
    connected();
    card();
    await listed();
    expect(screen.getByRole("button", { name: "Adicionar canais de origem" })).toBeDisabled();

    await userEvent.click(origin("Casa de testes"));

    expect(screen.getByRole("button", { name: "Adicionar 1 canal de origem" })).toBeEnabled();
    await userEvent.click(origin("Casa de testes"));
    expect(screen.getByRole("button", { name: "Adicionar canais de origem" })).toBeDisabled();
  });

  it("saves one channel as the private test destination and says publishing is not verified", async () => {
    connected();
    card();
    await listed();
    expect(screen.getByText(/Permissão de publicação no destino ainda não verificada/)).toBeVisible();

    await userEvent.click(destination("Casa de testes"));
    await userEvent.click(screen.getByRole("button", { name: "Usar como canal privado de teste" }));

    expect(await screen.findByText("Destino salvo.")).toBeVisible();
    expect(calls("PUT", "telegram-channels/destination").map((call) => call.body)).toEqual([
      { chat_id: HOUSE.chat_id },
    ]);
    const house = row("Casa de testes");
    expect(within(house).getByText("destino cadastrado")).toBeVisible();
    // choosing it never claims that the bot can publish there
    expect(screen.getByText(/Permissão de publicação no destino ainda não verificada/)).toBeVisible();
    expect(screen.getByText("não verificado")).toBeVisible();
  });

  it("warns that a public channel is not a private test destination, without forbidding it", async () => {
    connected();
    card();
    await listed();

    await userEvent.click(destination("Ofertas Tech"));

    expect(screen.getByText(/canal público/)).toBeVisible();
    expect(screen.getByRole("button", { name: "Usar como canal privado de teste" })).toBeEnabled();
  });

  it("never lets one chat be both: a source cannot be the destination and the reverse", async () => {
    connected();
    api.seedChannels(workspaceId, [OFFERS.chat_id], HOUSE.chat_id);
    card();
    await listed();

    expect(destination("Ofertas Tech")).toBeDisabled();
    expect(origin("Casa de testes")).toBeDisabled();
    expect(destination("Casa de testes")).toBeChecked();
  });

  it("registers what was chosen in the same registry as the typed ids", async () => {
    connected();
    api.seedChannels(workspaceId, [MANUAL]);
    card();
    await listed();

    await userEvent.click(origin("Ofertas Tech"));
    await userEvent.click(screen.getByRole("button", { name: "Adicionar 1 canal de origem" }));
    await screen.findByText("1 canal de origem adicionado.");

    const list = screen.getByRole("list", { name: "Canais de origem cadastrados" });
    expect(within(list).getAllByRole("listitem").map((item) => item.textContent)).toEqual([
      expect.stringContaining(MANUAL),
      expect.stringContaining(OFFERS.chat_id),
    ]);
    // the registry shows the name where the list knows it
    expect(within(list).getByText("Ofertas Tech")).toBeVisible();
  });

  it("stops at the first refusal, keeps what was saved and what was not", async () => {
    connected();
    api.seedChannels(workspaceId, [], null);
    card();
    await listed();
    await userEvent.click(origin("Ofertas Tech"));
    await userEvent.click(origin("Casa de testes"));
    await userEvent.click(origin("Alfa Cupons"));
    let posts = 0;
    api.beforeReply = async (request) => {
      if (request.method === "POST" && request.path.endsWith("/sources") && ++posts === 2) {
        api.failNext = errorReply(503, "DATABASE_UNAVAILABLE");
      }
    };

    await userEvent.click(screen.getByRole("button", { name: "Adicionar 3 canais de origem" }));

    expect(await screen.findByRole("alert")).toHaveTextContent("1 de 3 canais adicionados");
    expect(screen.getByRole("alert")).toHaveTextContent("temporariamente indisponível");
    expect(calls("POST", "telegram-channels/sources")).toHaveLength(2); // it did not go on to the third
    expect(origin("Casa de testes")).toBeChecked();
    expect(origin("Alfa Cupons")).toBeChecked();
    expect(origin("Ofertas Tech")).toBeDisabled(); // saved
  });

  it("does not offer more than fits in the limit of source channels", async () => {
    connected();
    api.seedChannels(
      workspaceId,
      Array.from({ length: 49 }, (_, index) => `-100${3000000000 + index}`),
    );
    card();
    await listed();

    await userEvent.click(origin("Ofertas Tech"));
    await userEvent.click(origin("Casa de testes"));

    expect(screen.getByText(/Só cabe mais 1 canal de origem/)).toBeVisible();
    expect(screen.getByRole("button", { name: "Adicionar 2 canais de origem" })).toBeDisabled();
    await userEvent.click(origin("Casa de testes"));
    expect(screen.getByRole("button", { name: "Adicionar 1 canal de origem" })).toBeEnabled();
  });

  it("filters the list by name, ignoring case and accents", async () => {
    connected([
      OFFERS,
      HOUSE,
      { chat_id: "-1001000000004", title: "Promoções do Ângelo", kind: "channel", private: false },
    ]);
    card();
    await listed();

    await userEvent.type(screen.getByLabelText("Filtrar pelo nome"), "angelo");

    expect(screen.getByText("Promoções do Ângelo")).toBeVisible();
    expect(screen.queryByText("Ofertas Tech")).toBeNull();
    await userEvent.clear(screen.getByLabelText("Filtrar pelo nome"));
    await userEvent.type(screen.getByLabelText("Filtrar pelo nome"), "zzz");
    expect(screen.getByText("Nenhum canal com esse nome.")).toBeVisible();
  });

  it("keeps a chosen channel chosen while the list is filtered and reloaded", async () => {
    connected();
    card();
    await listed();
    await userEvent.click(origin("Alfa Cupons"));

    await userEvent.type(screen.getByLabelText("Filtrar pelo nome"), "casa");
    await userEvent.clear(screen.getByLabelText("Filtrar pelo nome"));
    await act(() => new Promise((resolve) => setTimeout(resolve, 80))); // a few polls go by

    expect(origin("Alfa Cupons")).toBeChecked();
  });

  it("shows the names as plain text, whatever they contain", async () => {
    connected([{ ...OFFERS, title: '<img src=x onerror="alert(1)"> <b>negrito</b>' }]);
    card();

    expect(await screen.findByText('<img src=x onerror="alert(1)"> <b>negrito</b>')).toBeVisible();
    expect(document.querySelector("img")).toBeNull();
    expect(document.querySelector("b")).toBeNull();
  });
});

describe("updating the list", () => {
  it("asks the agent for a new reading and shows the new list when it arrives", async () => {
    connected([OFFERS]);
    card();
    await listed();

    await userEvent.click(screen.getByRole("button", { name: "Atualizar lista" }));

    expect(await screen.findByText(/Atualizando a lista no PC/)).toBeVisible();
    expect(calls("POST", "telegram-chats/refresh")).toHaveLength(1);
    expect(screen.getByRole("button", { name: "Atualizar lista" })).toBeDisabled();

    api.seedChats(workspaceId, [OFFERS, HOUSE]); // the PC answered
    expect(await screen.findByText("Casa de testes")).toBeVisible();
    await waitFor(() => expect(screen.queryByText(/Atualizando a lista no PC/)).toBeNull());
    expect(screen.getByRole("button", { name: "Atualizar lista" })).toBeEnabled();
  });

  it("explains a refusal in plain Portuguese when the agent went away meanwhile", async () => {
    connected([OFFERS]);
    card(60_000); // no poll in between: the screen still believes it is connected
    await listed();
    api.setAgent(workspaceId, { connected: false });

    await userEvent.click(screen.getByRole("button", { name: "Atualizar lista" }));

    expect(await screen.findByRole("alert")).toHaveTextContent("O agente não está conectado");
    expect(document.body).not.toHaveTextContent("server text that must never reach the screen");
  });
});

describe("answers that arrive out of order, and a page nobody is looking at", () => {
  it("does not let an older read undo the answer to a click on Atualizar lista", async () => {
    connected([OFFERS]);
    let release: () => void = () => {};
    const held = new Promise<void>((resolve) => {
      release = resolve;
    });
    let reads = 0;
    let heldAnswered = false;
    let staleRead: Promise<void> | null = null;
    api.beforeReply = async (request) => {
      if (request.method === "GET" && request.path.endsWith("/telegram-chats") && ++reads === 2) {
        staleRead = held;
        await held;
        heldAnswered = true;
      }
    };
    api.snapshotReads = true; // the held read answers with what was true when it arrived
    card(10);
    await listed();
    await waitFor(() => expect(staleRead).not.toBeNull());

    await userEvent.click(screen.getByRole("button", { name: "Atualizar lista" }));
    expect(await screen.findByText(/Atualizando a lista no PC/)).toBeVisible();
    api.beforeReply = async (request) => {
      if (request.method === "GET") await new Promise(() => {}); // no newer read from here on
    };
    expect(heldAnswered).toBe(false);
    release();
    await waitFor(() => expect(heldAnswered).toBe(true));
    await new Promise((resolve) => setTimeout(resolve, 50));

    expect(screen.getByText(/Atualizando a lista no PC/)).toBeVisible();
  });

  it("stops asking while the page is hidden", async () => {
    connected([OFFERS]);
    card(10);
    await listed();

    Object.defineProperty(document, "hidden", { configurable: true, get: () => true });
    await new Promise((resolve) => setTimeout(resolve, 40));
    const before = api.calls.length;
    await new Promise((resolve) => setTimeout(resolve, 60));

    expect(api.calls.length).toBe(before);
  });

  it("forgets a choice once the same channel was registered by its typed id", async () => {
    connected();
    card();
    await listed();
    await userEvent.click(origin("Ofertas Tech"));
    expect(screen.getByRole("button", { name: "Adicionar 1 canal de origem" })).toBeEnabled();

    await userEvent.type(screen.getByLabelText("ID do canal de origem"), OFFERS.chat_id);
    await userEvent.click(screen.getByRole("button", { name: "Adicionar canal" }));
    await screen.findByText("Canal adicionado.");

    expect(screen.getByRole("button", { name: "Adicionar canais de origem" })).toBeDisabled();
    expect(calls("POST", "telegram-channels/sources")).toHaveLength(1); // not registered twice
  });
});

describe("failures and isolation", () => {
  it("says it does not know when the list cannot be read, and the manual registry still works", async () => {
    api.failPath = { match: /telegram-chats$/, reply: errorReply(503, "DATABASE_UNAVAILABLE") };
    card();

    const alert = await screen.findByRole("alert");
    expect(alert).toHaveTextContent("temporariamente indisponível");
    expect(screen.queryByRole("checkbox")).toBeNull();
    await userEvent.type(screen.getByLabelText("ID do canal de origem"), MANUAL);
    await userEvent.click(screen.getByRole("button", { name: "Adicionar canal" }));
    expect(await screen.findByText("Canal adicionado.")).toBeVisible();

    api.failPath = null;
    connected();
    await userEvent.click(within(alert).getByRole("button", { name: "Tentar novamente" }));
    expect(await screen.findByText("Ofertas Tech")).toBeVisible();
  });

  it("keeps the typed-id registry working with Telegram disconnected", async () => {
    api.setAgent(workspaceId, { paired: true, connected: true, telegram_state: "disconnected" });
    card();
    await screen.findByText("Telegram desconectado");

    await userEvent.type(screen.getByLabelText("ID do canal de origem"), MANUAL);
    await userEvent.click(screen.getByRole("button", { name: "Adicionar canal" }));
    await userEvent.type(screen.getByLabelText("ID do canal privado de teste"), "-1002000000001");
    await userEvent.click(screen.getByRole("button", { name: "Salvar destino" }));

    expect(await screen.findByText("Destino salvo.")).toBeVisible();
    expect(api.channels.get(workspaceId)?.sources.map((source) => source.chat_id)).toEqual([MANUAL]);
  });

  it("shows only the signed-in user's channels, never another workspace's", async () => {
    const bob = api.seedWorkspace("user_b", "Loja do Bob");
    connected([OFFERS]);
    api.setAgent(bob.id, { paired: true, connected: true, telegram_state: "connected" });
    api.seedChats(bob.id, [{ ...HOUSE, title: "Só do Bob" }]);
    const view = card();
    expect(await screen.findByText("Ofertas Tech")).toBeVisible();

    clerk.userId = "user_b";
    view.rerender(
      <SessionGate>
        <TelegramChannelsCard workspaceId={bob.id} pollMs={20} />
      </SessionGate>,
    );

    expect(await screen.findByText("Só do Bob")).toBeVisible();
    expect(screen.queryByText("Ofertas Tech")).toBeNull();
    for (const call of api.calls.filter((c) => c.path.includes("telegram-chats"))) {
      expect([workspaceId, bob.id].some((id) => call.path.includes(id))).toBe(true);
    }
  });

  it("is told the workspace does not exist when it is not the user's own", async () => {
    api.seedWorkspace("user_b", "Loja do Bob");
    clerk.userId = "user_b";
    const alice = workspaceId;
    render(
      <SessionGate>
        <TelegramChannelsCard workspaceId={alice} pollMs={20} />
      </SessionGate>,
    );

    expect((await screen.findAllByRole("alert"))[0]).toHaveTextContent("Workspace não encontrado");
    expect(screen.queryByText("Ofertas Tech")).toBeNull();
  });
});
