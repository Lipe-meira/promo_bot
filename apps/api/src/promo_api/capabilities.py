"""What a workspace can do today, stated honestly.

Nothing here is read from configuration that a user could flip: a capability becomes available
only when the code that implements it ships. Until then the reason is explicit, so the web app
can show a feature as unavailable instead of faking it.
"""

from __future__ import annotations

from datetime import UTC, datetime
from uuid import UUID

from promo_api.schemas import (
    AgentStatusOut,
    CapabilitiesOut,
    Capability,
    ComponentStatus,
    WorkspaceStatusOut,
)

_CAPABILITIES: tuple[Capability, ...] = (
    Capability(key="workspace_settings", title="Configurações do workspace", available=True),
    # Shipped with the local agent: the login happens on the owner's PC and the session stays there.
    Capability(
        key="telegram_connection",
        title="Conexão com o Telegram no seu PC (agente local, somente leitura)",
        available=True,
    ),
    Capability(
        key="channel_selection",
        title="Escolha de canais pelo nome (permissão de publicação não verificada)",
        available=True,
    ),
    Capability(
        key="manual_channel_registry",
        title="Cadastro manual de canais (sem verificar acesso do bot)",
        available=True,
    ),
    Capability(
        key="local_agent_test",
        title="Agente local no seu PC: iniciar e parar um processo de teste",
        available=True,
    ),
    Capability(
        key="aliexpress_credentials",
        title="Credenciais AliExpress",
        available=False,
        reason_code="REQUIRES_SECRET_VAULT",
        reason="Nenhuma credencial é aceita antes do cofre de segredos existir.",
    ),
    Capability(
        key="relay_automation",
        title="Clonagem automática de promoções",
        available=False,
        reason_code="REQUIRES_WORKER_SUPERVISOR",
        reason="Os workers hospedados por workspace ainda não foram implementados.",
    ),
    Capability(
        key="promotion_history",
        title="Histórico de promoções",
        available=False,
        reason_code="REQUIRES_WORKER_SUPERVISOR",
        reason="Só existirá quando um worker real registrar promoções deste workspace.",
    ),
    Capability(
        key="automatic_publishing",
        title="Publicação automática",
        available=False,
        reason_code="REQUIRES_EXPLICIT_AUTHORIZATION",
        reason="Permanece desabilitada até validação e autorização explícitas.",
    ),
)


def workspace_capabilities(workspace_id: UUID) -> CapabilitiesOut:
    return CapabilitiesOut(
        workspace_id=workspace_id,
        capabilities=[item.model_copy() for item in _CAPABILITIES],
    )


def telegram_component(agent: AgentStatusOut) -> ComponentStatus:
    """The Telegram session on the owner's PC, as the paired agent last reported it. A silent
    agent vouches for nothing: its state is unknown, never "not connected"."""

    if not agent.paired:
        return ComponentStatus(
            state="not_connected",
            reason="Nenhum agente pareado: o Telegram é conectado no seu PC pelo agente local.",
        )
    if not agent.connected:
        return ComponentStatus(
            state="unknown",
            reason="Agente sem contato: o estado do Telegram no PC é desconhecido.",
        )
    heard = agent.last_seen_at
    if agent.telegram_state == "connected":
        return ComponentStatus(
            state="connected",
            reason="Conta conectada no PC, somente leitura. O bot ainda não usa esta sessão.",
            last_heartbeat_at=heard,
        )
    if agent.telegram_state == "unreachable":
        return ComponentStatus(
            state="unknown",
            reason="O Telegram não respondeu à última verificação feita pelo PC.",
            last_heartbeat_at=heard,
        )
    return ComponentStatus(
        state="not_connected",
        reason="Agente conectado, sem sessão do Telegram no PC. Rode: promo-agent telegram login",
        last_heartbeat_at=heard,
    )


def workspace_status(workspace_id: UUID, agent: AgentStatusOut) -> WorkspaceStatusOut:
    """No worker or credential exists yet, so nothing operates. The Telegram session is the one
    the paired agent reports, read only."""

    return WorkspaceStatusOut(
        workspace_id=workspace_id,
        operational=False,
        worker=ComponentStatus(
            state="not_provisioned",
            reason="Nenhum worker foi provisionado para este workspace.",
        ),
        telegram=telegram_component(agent),
        aliexpress=ComponentStatus(
            state="not_configured",
            reason="Nenhuma credencial AliExpress foi configurada.",
        ),
        checked_at=datetime.now(UTC),
    )
