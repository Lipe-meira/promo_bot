"use client";

import { useCallback, useEffect, useMemo, useRef, useState } from "react";

import { ApiClientError, NETWORK_ERROR } from "@/lib/api/client";
import { describeError } from "@/lib/api/messages";
import type { AvailableChats, TelegramChannels } from "@/lib/api/types";
import { useSession } from "@/lib/session";

import { ErrorView } from "./states";
import { TelegramConnectionStatus } from "./telegram-connection";

const TIMEOUT_MS = 10_000;

/** The answer, or a network error if none comes: silence must not leave the screen as it was. */
function answerWithin<T>(request: Promise<T>, ms: number): Promise<T> {
  return new Promise((resolve, reject) => {
    const timer = setTimeout(
      () => reject(new ApiClientError(0, NETWORK_ERROR, "No answer in time.")),
      ms,
    );
    request.then(resolve, reject).finally(() => clearTimeout(timer));
  });
}

/** Lower case without accents, so "angelo" finds "Ângelo". */
const plain = (text: string) =>
  text
    .normalize("NFD")
    .replace(/[̀-ͯ]/g, "")
    .toLowerCase();

const KIND = { channel: "Canal", supergroup: "Supergrupo" } as const;

/**
 * The channels the account on the owner's PC can read, as the API last answered: polled while the
 * page is visible, answers older than the one on screen are ignored, and a failed or silent read
 * leaves *nothing* on screen rather than the old list.
 */
export function useAvailableChats(workspaceId: string, pollMs: number, timeoutMs = TIMEOUT_MS) {
  const { api } = useSession();
  const apiRef = useRef(api);
  apiRef.current = api;
  const [data, setData] = useState<AvailableChats | null>(null);
  const [readError, setReadError] = useState<string | null>(null);
  const issued = useRef(0);
  const applied = useRef(0);

  const read = useCallback(async () => {
    const mine = ++issued.current;
    try {
      const answer = await answerWithin(apiRef.current.getTelegramChats(workspaceId), timeoutMs);
      if (mine > applied.current) {
        applied.current = mine;
        setData(answer);
        setReadError(null);
      }
    } catch (error) {
      if (mine > applied.current) {
        applied.current = mine;
        setData(null);
        setReadError(describeError(error));
      }
    }
  }, [workspaceId, timeoutMs]);

  useEffect(() => {
    let active = true;
    let timer: ReturnType<typeof setTimeout>;
    const tick = async () => {
      if (!document.hidden) await read();
      if (active) timer = setTimeout(tick, pollMs);
    };
    void tick();
    return () => {
      active = false;
      clearTimeout(timer);
    };
  }, [read, pollMs]);

  /** An answer to a change the owner just made: newer than any read still on its way. */
  const answered = useCallback((answer: AvailableChats) => {
    applied.current = ++issued.current;
    setData(answer);
    setReadError(null);
  }, []);

  return { data, readError, read, answered };
}

export type AvailableChatsView = ReturnType<typeof useAvailableChats>;

/**
 * Pick source channels and the private test destination by name, from what the account on the
 * owner's PC can read. The list comes from the paired agent, never from this browser or from the
 * server talking to Telegram. Picking registers exactly what typing the id would; nothing here
 * claims that the bot can read a source or publish to the destination.
 */
export function TelegramChatPicker({
  workspaceId,
  available,
  config,
  busy,
  timeoutMs = TIMEOUT_MS,
  onAddSources,
  onSetDestination,
}: {
  workspaceId: string;
  available: AvailableChatsView;
  config: TelegramChannels;
  /** Another change of the card is in flight: nothing else may be sent meanwhile. */
  busy: boolean;
  timeoutMs?: number;
  /** Registers the ids one after the other; calls `saved` for each one the server accepted. */
  onAddSources: (chatIds: string[], saved: (chatId: string) => void) => Promise<void>;
  /** Resolves true only when the server accepted the destination. */
  onSetDestination: (chatId: string) => Promise<boolean>;
}) {
  const { api } = useSession();
  const { data, readError, read, answered } = available;
  const [notice, setNotice] = useState<string | null>(null);
  const [refreshing, setRefreshing] = useState(false);
  const [filter, setFilter] = useState("");
  const [picked, setPicked] = useState<ReadonlySet<string>>(new Set());
  const [destinationPick, setDestinationPick] = useState<string | null>(null);

  const registered = useMemo(
    () => new Set(config.sources.map((source) => source.chat_id)),
    [config.sources],
  );
  const destination = config.destination?.chat_id ?? null;
  const connected = data?.connection === "connected";
  const chats = useMemo(() => (connected && data ? data.chats : []), [connected, data]);
  const visible = useMemo(() => {
    const needle = plain(filter.trim());
    return needle ? chats.filter((chat) => plain(chat.title).includes(needle)) : chats;
  }, [chats, filter]);

  // What is chosen is judged against the list on screen *now*: a channel that left it, or that
  // was registered meanwhile, is no longer chosen.
  const chosen = chats.filter((chat) => picked.has(chat.chat_id) && !registered.has(chat.chat_id));
  const room = config.max_sources - config.sources.length;
  const tooMany = chosen.length > room;
  // The destination too: one picked from a list that has since gone (another account is
  // connected now) is not picked, and cannot be saved without being seen.
  const destinationChat = chats.find((chat) => chat.chat_id === destinationPick) ?? null;
  const chosenDestination = destinationChat?.chat_id ?? null;

  const addLabel =
    chosen.length === 0
      ? "Adicionar canais de origem"
      : `Adicionar ${chosen.length} ${chosen.length === 1 ? "canal" : "canais"} de origem`;

  function toggle(chatId: string) {
    setPicked((previous) => {
      const next = new Set(previous);
      if (!next.delete(chatId)) next.add(chatId);
      return next;
    });
  }

  async function addChosen() {
    setNotice(null);
    await onAddSources(
      chosen.map((chat) => chat.chat_id),
      (chatId) =>
        setPicked((previous) => {
          const next = new Set(previous);
          next.delete(chatId);
          return next;
        }),
    );
  }

  async function saveDestination() {
    if (chosenDestination === null) return;
    setNotice(null);
    if (await onSetDestination(chosenDestination)) setDestinationPick(null);
  }

  async function refresh() {
    setRefreshing(true);
    setNotice(null);
    try {
      answered(await answerWithin(api.refreshTelegramChats(workspaceId), timeoutMs));
    } catch (error) {
      setNotice(describeError(error));
      await read();
    } finally {
      setRefreshing(false);
    }
  }

  // Connected, but the PC has not handed over a list of this account yet (the account was just
  // connected or changed): saying "no channels" here would be a claim nobody has checked.
  const awaiting = connected && data?.refreshed_at === null && chats.length === 0;
  const pending = connected && data?.refresh_pending === true && !awaiting;

  return (
    <div>
      <h3>Escolher pelos nomes</h3>
      <p className="muted">
        Os canais abaixo são os que a conta conectada no seu PC consegue ler. Quem os lê é o agente
        local; o servidor nunca fala com o Telegram.
      </p>
      {data === null && readError === null ? (
        <p className="muted" aria-live="polite">
          Consultando o Telegram…
        </p>
      ) : null}
      {readError !== null ? <ErrorView message={readError} onRetry={() => void read()} /> : null}
      {data !== null ? <TelegramConnectionStatus connection={data.connection} /> : null}

      <div className="button-row">
        <button
          type="button"
          className="button button-secondary"
          disabled={!connected || pending || refreshing || busy}
          onClick={() => void refresh()}
        >
          Atualizar lista
        </button>
      </div>
      {pending ? (
        <p className="muted" aria-live="polite">
          Atualizando a lista no PC…
        </p>
      ) : null}

      {awaiting ? (
        <p className="muted" aria-live="polite">
          Aguardando a lista de canais da conta conectada no PC…
        </p>
      ) : null}
      {connected && !awaiting && chats.length === 0 ? (
        <p className="muted">A conta não participa de nenhum canal ou supergrupo.</p>
      ) : null}
      {connected && chats.length > 0 ? (
        <>
          <div className="field">
            <label htmlFor={`chat-filter-${workspaceId}`}>Filtrar pelo nome</label>
            <input
              id={`chat-filter-${workspaceId}`}
              value={filter}
              autoComplete="off"
              spellCheck={false}
              maxLength={64}
              onChange={(event) => setFilter(event.target.value)}
            />
          </div>
          {visible.length === 0 ? (
            <p className="muted">Nenhum canal com esse nome.</p>
          ) : (
            <ul className="channel-list" aria-label="Canais que a conta consegue ler">
              {visible.map((chat) => {
                const isSource = registered.has(chat.chat_id);
                const isDestination = destination === chat.chat_id;
                return (
                  <li key={chat.chat_id} className="channel-row">
                    <div>
                      <strong>{chat.title}</strong>{" "}
                      <span className="badge badge-off">{KIND[chat.kind]}</span>{" "}
                      <span className="badge badge-off">
                        {chat.private ? "privado" : "público"}
                      </span>
                      <div className="muted meta-row">
                        <code>{chat.chat_id}</code>
                        {isSource ? <>{" · "}<span>origem cadastrada</span></> : null}
                        {isDestination ? <>{" · "}<span>destino cadastrado</span></> : null}
                      </div>
                    </div>
                    <div className="picks">
                      <label>
                        <input
                          type="checkbox"
                          aria-label={`Origem: ${chat.title}`}
                          checked={isSource || picked.has(chat.chat_id)}
                          disabled={busy || isSource || isDestination}
                          onChange={() => toggle(chat.chat_id)}
                        />{" "}
                        Origem
                      </label>
                      <label>
                        <input
                          type="radio"
                          name={`destination-${workspaceId}`}
                          aria-label={`Destino: ${chat.title}`}
                          checked={(chosenDestination ?? destination) === chat.chat_id}
                          disabled={busy || isSource}
                          onChange={() => setDestinationPick(chat.chat_id)}
                        />{" "}
                        Destino
                      </label>
                    </div>
                  </li>
                );
              })}
            </ul>
          )}

          <div className="button-row">
            <button
              type="button"
              className="button"
              disabled={busy || chosen.length === 0 || tooMany}
              onClick={() => void addChosen()}
            >
              {addLabel}
            </button>
            <button
              type="button"
              className="button button-secondary"
              disabled={busy || chosenDestination === null || chosenDestination === destination}
              onClick={() => void saveDestination()}
            >
              Usar como canal privado de teste
            </button>
          </div>
          {tooMany ? (
            <p className="hint hint-error">
              {room > 0
                ? `Só cabe mais ${room} ${room === 1 ? "canal" : "canais"} de origem: desmarque algum.`
                : "O limite de canais de origem foi atingido."}
            </p>
          ) : null}
          {destinationChat && !destinationChat.private ? (
            <p className="hint">
              Este é um canal público; um destino de teste deve ser um canal privado. Você ainda
              pode escolhê-lo.
            </p>
          ) : null}
          <p className="muted">
            Permissão de publicação no destino ainda não verificada: escolher o canal não prova
            que o bot pode publicar nele.
          </p>
        </>
      ) : null}

      {notice ? (
        <p className="form-error" role="alert">
          {notice}
        </p>
      ) : null}
    </div>
  );
}
