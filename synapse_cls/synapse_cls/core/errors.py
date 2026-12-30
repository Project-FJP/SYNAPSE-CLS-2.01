from __future__ import annotations


class GovernanceDeniedError(PermissionError):
    """Ausgelöst bei fehlenden Aktionsrechten, Trust-Verstoß oder aktiver Quarantäne."""


class SecretDetectedError(GovernanceDeniedError):
    """Ausgelöst, wenn der Write-Pre-Filter harte Secrets (Keys/Tokens) erkennt."""

    def __init__(
        self,
        message: str,
        *,
        rule_ids: tuple[str, ...] = (),
        fields: tuple[str, ...] = (),
    ) -> None:
        super().__init__(message)
        self.rule_ids = rule_ids
        self.fields = fields


class AgentIdentityMismatchError(GovernanceDeniedError):
    """Ausgelöst, wenn ein explizit übergebener agent_id von SYNAPSE_MCP_AGENT_ID abweicht."""


class RateLimitExceededError(GovernanceDeniedError):
    """Ausgelöst bei Überschreitung von `agent_policies.rate_limit_per_min`."""


class EpisodeNotFoundError(LookupError):
    """Ausgelöst, wenn eine Ziel-Episode nicht existiert."""


class DuplicateEpisodeError(ValueError):
    """Ausgelöst, wenn eine explizite episode_id bereits mit abweichendem Inhalt existiert."""


class _PruningCircuitBreakerTripped(Exception):
    def __init__(self, reason: str, post_error_rate: float) -> None:
        super().__init__(reason)
        self.reason = reason
        self.post_error_rate = post_error_rate
