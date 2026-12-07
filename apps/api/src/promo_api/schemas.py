"""HTTP contracts. These models are the single source of the OpenAPI document and, through it,
of the TypeScript types used by the web app."""

from __future__ import annotations

import unicodedata
from datetime import datetime
from functools import lru_cache
from typing import Annotated, Literal
from uuid import UUID
from zoneinfo import available_timezones

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, StrictBool, model_validator

Role = Literal["owner"]


@lru_cache(maxsize=1)
def _timezones() -> frozenset[str]:
    return frozenset(available_timezones())


def _workspace_name(value: str) -> str:
    cleaned = " ".join(unicodedata.normalize("NFC", value).split())
    if not 2 <= len(cleaned) <= 60:
        raise ValueError("name must have 2 to 60 characters")
    if any(unicodedata.category(char).startswith("C") for char in cleaned):
        raise ValueError("name cannot contain control characters")
    return cleaned


def _timezone(value: str) -> str:
    if value not in _timezones():
        raise ValueError("timezone must be a valid IANA time zone")
    return value


WorkspaceName = Annotated[str, Field(max_length=200), AfterValidator(_workspace_name)]
Timezone = Annotated[str, Field(max_length=64), AfterValidator(_timezone)]


class _Request(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, hide_input_in_errors=True)


class WorkspaceCreate(_Request):
    name: WorkspaceName
    timezone: Timezone = "America/Sao_Paulo"


class WorkspaceUpdate(_Request):
    """Partial update guarded by optimistic concurrency: `version` is the one the client read."""

    version: int = Field(ge=1, strict=True)
    name: WorkspaceName | None = None
    timezone: Timezone | None = None


class WorkspaceOut(BaseModel):
    id: UUID
    name: str
    timezone: str
    version: int
    role: Role
    created_at: datetime
    updated_at: datetime


class WorkspaceSummary(BaseModel):
    id: UUID
    name: str
    role: Role


class UserOut(BaseModel):
    id: UUID
    email: str


class MeOut(BaseModel):
    user: UserOut
    workspaces: list[WorkspaceSummary]


# `unknown`: whoever would know (the agent on the PC) is silent; never presented as "not connected".
ComponentState = Literal[
    "not_provisioned", "not_connected", "not_configured", "connected", "unknown"
]


class ComponentStatus(BaseModel):
    """Real state only. `last_heartbeat_at` is the last time the component that reports this state
    was heard (the paired agent, for Telegram); null when nothing reports it."""

    state: ComponentState
    reason: str
    last_heartbeat_at: datetime | None = None


class WorkspaceStatusOut(BaseModel):
    workspace_id: UUID
    operational: bool
    worker: ComponentStatus
    telegram: ComponentStatus
    aliexpress: ComponentStatus
    checked_at: datetime


CapabilityKey = Literal[
    "workspace_settings",
    "telegram_connection",
    "channel_selection",
    "manual_channel_registry",
    "local_agent_test",
    "aliexpress_credentials",
    "relay_automation",
    "promotion_history",
    "automatic_publishing",
]
CapabilityReason = Literal[
    "NOT_IMPLEMENTED",
    "REQUIRES_SECRET_VAULT",
    "REQUIRES_WORKER_SUPERVISOR",
    "REQUIRES_TELEGRAM_CONNECTION",
    "REQUIRES_EXPLICIT_AUTHORIZATION",
]


class Capability(BaseModel):
    key: CapabilityKey
    title: str
    available: bool
    reason_code: CapabilityReason | None = None
    reason: str | None = None


class CapabilitiesOut(BaseModel):
    workspace_id: UUID
    capabilities: list[Capability]


# Same shape the bot accepts for a private channel or supergroup (src/promo_bot/config/schema.py),
# bounded in length. Strict on purpose: no trimming, no usernames, no links, no positive user ids.
CHAT_ID_PATTERN = r"^-100[1-9][0-9]{0,14}$"
ChatId = Annotated[str, Field(min_length=5, max_length=19, pattern=CHAT_ID_PATTERN)]
MAX_SOURCE_CHANNELS = 50


class ChatIdBody(_Request):
    chat_id: ChatId


class SourceChannelOut(BaseModel):
    chat_id: str
    created_at: datetime


class DestinationOut(BaseModel):
    chat_id: str
    updated_at: datetime


class TelegramChannelsOut(BaseModel):
    """What was registered by hand. `access_status` is always `not_verified`: saving an id does
    not prove that the bot can read the source or write to the destination."""

    workspace_id: UUID
    sources: list[SourceChannelOut]
    destination: DestinationOut | None
    max_sources: int
    access_status: Literal["not_verified"]


# What the paired PC says about its own Telegram session. `unreachable`: a session exists on the PC
# but Telegram did not answer; `disconnected`: there is none, or Telegram no longer accepts it.
TelegramState = Literal["connected", "disconnected", "unreachable"]
ChatKind = Literal["channel", "supergroup"]
MAX_AVAILABLE_CHATS = 500
MAX_CHAT_TITLE = 64

# Bidirectional overrides and isolates: they can make a title read differently from what it is.
_BIDI_CONTROLS = frozenset(chr(code) for code in (*range(0x202A, 0x202F), *range(0x2066, 0x206A)))


def _chat_title(value: str) -> str:
    """Display text only: NFC, no control or private-use characters, whitespace collapsed. Format
    characters that emoji sequences need (the zero-width joiner) are kept."""

    kept = "".join(
        " " if char.isspace() else char
        for char in unicodedata.normalize("NFC", value)
        if char not in _BIDI_CONTROLS
        and (char.isspace() or unicodedata.category(char) not in {"Cc", "Cs", "Co", "Cn"})
    )
    cleaned = " ".join(kept.split())
    if not cleaned:
        raise ValueError("title must have visible characters")
    return cleaned


ChatTitle = Annotated[str, Field(max_length=MAX_CHAT_TITLE), AfterValidator(_chat_title)]


class AvailableChatIn(_Request):
    """One channel or supergroup the account on the PC can read. Names are for display only."""

    chat_id: ChatId
    title: ChatTitle
    kind: ChatKind
    private: StrictBool


class AvailableChatsIn(_Request):
    """The whole list, as the agent read it from Telegram; it replaces the previous one."""

    chats: Annotated[list[AvailableChatIn], Field(max_length=MAX_AVAILABLE_CHATS)]

    @model_validator(mode="after")
    def _no_repeats(self) -> AvailableChatsIn:
        ids = [chat.chat_id for chat in self.chats]
        if len(ids) != len(set(ids)):
            raise ValueError("a chat can appear only once")
        return self


class AvailableChatsStoredOut(BaseModel):
    stored: int


class AvailableChatOut(BaseModel):
    chat_id: str
    title: str
    kind: ChatKind
    private: bool


# Why the list is (or is not) there: the three states the panel tells apart, plus the two before an
# agent can speak. `chats` is empty unless `connection` is `connected`.
TelegramConnection = Literal[
    "connected", "disconnected", "unreachable", "agent_offline", "agent_not_paired"
]


class AvailableChatsOut(BaseModel):
    """Channels the connected account can read, by name. Reading them proves nothing about the
    right to publish: `publish_permission` is always `not_verified`."""

    workspace_id: UUID
    connection: TelegramConnection
    chats: list[AvailableChatOut]
    refreshed_at: datetime | None
    refresh_pending: bool
    max_chats: int
    publish_permission: Literal["not_verified"]


ProcessState = Literal["running", "stopped"]
AgentAction = Literal["start", "stop"]
AgentEvent = Literal["start_failed", "exited"]


class PairingCodeOut(BaseModel):
    """Shown once to the signed-in owner, to be typed into the agent on their PC."""

    code: str
    expires_at: datetime


class AgentStatusOut(BaseModel):
    """What is known about the paired agent. While it is not connected the process state is
    `unknown`: an old report is never presented as the current state."""

    workspace_id: UUID
    paired: bool
    connected: bool
    process_state: Literal["running", "stopped", "unknown"]
    # Same rule as the process state: `unknown` while the agent is silent (or too old to say).
    telegram_state: Literal["connected", "disconnected", "unreachable", "unknown"]
    pending_action: AgentAction | None
    last_seen_at: datetime | None
    last_event: AgentEvent | None


class AgentCommandBody(BaseModel):
    """The whole vocabulary of the panel: start or stop. Never a program or its arguments."""

    model_config = ConfigDict(extra="forbid")

    action: AgentAction


class AgentPairBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    code: str = Field(min_length=12, max_length=20)


class AgentPairedOut(BaseModel):
    agent_token: str
    workspace_id: UUID


class AgentSync(BaseModel):
    """The agent's report. Extra fields are refused, so nothing else (a credential, for
    instance) can be sent here by mistake."""

    model_config = ConfigDict(extra="forbid")

    process_state: ProcessState
    completed_command_id: int | None = Field(default=None, ge=1, strict=True)
    last_event: AgentEvent | None = None
    closing: bool = Field(default=False, strict=True)
    # Absent in agents that predate the Telegram connection: the state is then left as it was.
    telegram_state: TelegramState | None = None
    # True while the names this API holds may be of an account that is no longer the one on the
    # PC (it was changed and the new account's list has not arrived): they are dropped, and the
    # state is left alone, since the new account may well be connected.
    chats_stale: bool = Field(default=False, strict=True)


class AgentCommandOut(BaseModel):
    id: int
    action: AgentAction


class AgentSyncOut(BaseModel):
    command: AgentCommandOut | None
    poll_interval_seconds: int
    # The owner asked, in the panel, for a new reading of the channel list.
    refresh_chats: bool = False


class HealthOut(BaseModel):
    status: Literal["ok"]


class ReadinessOut(BaseModel):
    status: Literal["ready"]
    database: Literal["ok"]
