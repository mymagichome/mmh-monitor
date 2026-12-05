"""Updates of the components MMH manages: MMH components, HA Core and HA OS.

This check is informational: it never changes the site level. It tracks the
installed and available version of each managed component so the central
services (and Claude, through the gateway) know what can be installed with
the ``mmh_monitor.install_updates`` service.

Other pending updates (add-ons, third-party HACS repositories) are only
counted in ``details``.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

from homeassistant.const import STATE_ON
from homeassistant.core import HomeAssistant, State

from ..const import MAX_DETAIL_ITEMS
from ..install_record import reconcile_system_install
from ..models import CheckResult, HealthLevel
from ..thresholds import Threshold
from .base import BaseCheck

CORE_UPDATE_ENTITY = "update.home_assistant_core_update"
CORE_TITLE = "Home Assistant Core"
OS_UPDATE_ENTITY = "update.home_assistant_operating_system_update"
OS_TITLE = "Home Assistant Operating System"

# MMH components publish their releases in the mymagichome GitHub organization.
MMH_RELEASE_URL = re.compile(r"^https://github\.com/mymagichome/", re.IGNORECASE)
MMH_ENTITY_PREFIX = "update.mmh_"

# HACS integrations show their brand icon; cards and themes do not. Updating
# an integration only takes effect after Home Assistant restarts.
_INTEGRATION_PICTURE = re.compile(r"/brands/integration/([a-z0-9_]+)/")

# Pre-releases: v0.7.6-beta.2, 1.0.0-rc.1, 2026.12.0b1, 2026.12.0.dev2026…
_PRERELEASE = re.compile(r"(alpha|beta|rc|dev|pre)|\d(a|b)\d", re.IGNORECASE)

SCOPE_MMH = "mmh"
SCOPE_CORE = "core"
SCOPE_OS = "os"
SCOPES = (SCOPE_MMH, SCOPE_CORE, SCOPE_OS)


@dataclass(frozen=True, slots=True)
class ManagedUpdate:
    """One update entity that MMH manages."""

    scope: str
    entity_id: str
    name: str
    installed: str | None
    latest: str | None
    pending: bool
    in_progress: bool
    #: Integration domain for HACS integrations (restart needed), else None.
    integration: str | None
    #: The available version is a pre-release (beta, rc…).
    prerelease: bool = False

    def as_dict(self) -> dict[str, Any]:
        """Return a JSON-friendly representation."""
        return {
            "entity_id": self.entity_id,
            "nome": self.name,
            "instalada": self.installed,
            "disponivel": self.latest,
            "pendente": self.pending,
            "beta": self.prerelease,
        }


def classify(state: State) -> str | None:
    """Return the scope of an update entity, or None when MMH does not manage it."""
    title = state.attributes.get("title")
    if state.entity_id == CORE_UPDATE_ENTITY or title == CORE_TITLE:
        return SCOPE_CORE
    if state.entity_id == OS_UPDATE_ENTITY or title == OS_TITLE:
        return SCOPE_OS
    release_url = state.attributes.get("release_url") or ""
    if MMH_RELEASE_URL.match(release_url) or state.entity_id.startswith(MMH_ENTITY_PREFIX):
        return SCOPE_MMH
    return None


def _name(state: State, scope: str) -> str:
    if scope == SCOPE_CORE:
        return "HA Core"
    if scope == SCOPE_OS:
        return "HA OS"
    return str(
        state.attributes.get("friendly_name")
        or state.attributes.get("title")
        or state.entity_id
    )


def managed_updates(hass: HomeAssistant) -> list[ManagedUpdate]:
    """Every managed update entity, pending or not, sorted by scope and name."""
    items: list[ManagedUpdate] = []
    for state in hass.states.async_all("update"):
        scope = classify(state)
        if scope is None:
            continue
        picture = str(state.attributes.get("entity_picture") or "")
        match = _INTEGRATION_PICTURE.search(picture) if scope == SCOPE_MMH else None
        items.append(
            ManagedUpdate(
                scope=scope,
                entity_id=state.entity_id,
                name=_name(state, scope),
                installed=state.attributes.get("installed_version"),
                latest=state.attributes.get("latest_version"),
                pending=state.state == STATE_ON,
                in_progress=bool(state.attributes.get("in_progress")),
                integration=match.group(1) if match else None,
                prerelease=is_prerelease(state.attributes.get("latest_version")),
            )
        )
    order = {scope: i for i, scope in enumerate(SCOPES)}
    items.sort(key=lambda u: (order[u.scope], u.name.lower()))
    return items


def is_prerelease(version: str | None) -> bool:
    """True for beta, release-candidate and development versions."""
    return bool(version) and bool(_PRERELEASE.search(str(version)))


def is_major(scope: str, installed: str | None, latest: str | None) -> bool:
    """True for releases that usually carry breaking changes.

    HA Core: a monthly release (``YYYY.M.0``). HA OS: a new major number.
    """
    if not latest:
        return False
    if scope == SCOPE_CORE:
        parts = latest.split(".")
        return len(parts) >= 3 and parts[2] == "0"
    if scope == SCOPE_OS:
        new = latest.split(".")[0]
        old = (installed or "").split(".")[0]
        return bool(old) and new != old
    return False


def _arrow(update: ManagedUpdate) -> str:
    return f"{update.name} {update.installed} → {update.latest}"


class UpdatesCheck(BaseCheck):
    """Pending updates of MMH components, HA Core and HA OS. Never a problem."""

    keys = ("updates",)

    async def async_run(self, thresholds: dict[str, Threshold]) -> list[CheckResult]:
        """Run the check."""
        managed = managed_updates(self.hass)
        pending = [u for u in managed if u.pending]
        managed_ids = {u.entity_id for u in managed}
        others = sorted(
            s.entity_id
            for s in self.hass.states.async_all("update")
            if s.state == STATE_ON and s.entity_id not in managed_ids
        )

        if pending:
            message = "Atualizações disponíveis: " + "; ".join(_arrow(u) for u in pending)
        else:
            message = "MMH, HA Core e HA OS em dia"

        def by_scope(scope: str) -> list[dict[str, Any]]:
            return [u.as_dict() for u in managed if u.scope == scope]

        core = next((u for u in managed if u.scope == SCOPE_CORE), None)
        details: dict[str, Any] = {
            "pendentes": [u.entity_id for u in pending],
            "mmh": by_scope(SCOPE_MMH)[:MAX_DETAIL_ITEMS],
            "core": (by_scope(SCOPE_CORE) or [None])[0],
            "os": (by_scope(SCOPE_OS) or [None])[0],
            "core_major": bool(
                core and core.pending and is_major(SCOPE_CORE, core.installed, core.latest)
            ),
            "outras_pendentes": len(others),
            "outras_entidades": others[:MAX_DETAIL_ITEMS],
            "ultima_instalacao": reconcile_system_install(
                self.hass, {u.entity_id: u.installed for u in managed}
            ),
        }
        # Informational only: pending updates never put a site in warning.
        return [
            CheckResult("updates", len(pending), None, HealthLevel.OK, message, details)
        ]
