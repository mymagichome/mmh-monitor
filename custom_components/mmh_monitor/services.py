"""The ``mmh_monitor.install_updates`` service.

This is the only action of the integration that changes the site. It installs
the pending updates of one scope at a time:

- ``mmh``: MMH components (HACS), one after another. Optionally restarts Home
  Assistant afterwards, which integrations need to load the new version.
- ``core``: Home Assistant Core. Monthly releases (``.0``) are skipped unless
  ``allow_major`` is set.
- ``os``: Home Assistant Operating System. A new major version is skipped
  unless ``allow_major`` is set.

Core and OS restart Home Assistant (or the host) themselves, so they are
started in the background and the response says what was started. A backup
is made first unless ``backup`` is false.
"""

from __future__ import annotations

import asyncio
import logging
from typing import Any

import voluptuous as vol
from homeassistant.core import (
    HomeAssistant,
    ServiceCall,
    ServiceResponse,
    SupportsResponse,
)
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import config_validation as cv
from homeassistant.util import dt as dt_util

from .checks.updates import (
    SCOPE_CORE,
    SCOPE_MMH,
    SCOPE_OS,
    SCOPES,
    ManagedUpdate,
    is_major,
    managed_updates,
)
from .const import DOMAIN

_LOGGER = logging.getLogger(__name__)

SERVICE_INSTALL_UPDATES = "install_updates"
ATTR_SCOPE = "scope"
ATTR_BACKUP = "backup"
ATTR_ALLOW_MAJOR = "allow_major"
ATTR_RESTART = "restart"

# update.install of a single HACS repository downloads a few MB.
INSTALL_TIMEOUT = 600  # seconds
BACKUP_TIMEOUT = 1800  # seconds

INSTALL_UPDATES_SCHEMA = vol.Schema(
    {
        vol.Required(ATTR_SCOPE): vol.In(SCOPES),
        vol.Optional(ATTR_BACKUP, default=True): cv.boolean,
        vol.Optional(ATTR_ALLOW_MAJOR, default=False): cv.boolean,
        vol.Optional(ATTR_RESTART, default=False): cv.boolean,
    }
)

_LOCK_KEY = f"{DOMAIN}_install_lock"


def async_setup_services(hass: HomeAssistant) -> None:
    """Register the integration services."""

    async def _handle(call: ServiceCall) -> ServiceResponse:
        return await async_install_updates(hass, **call.data)

    hass.services.async_register(
        DOMAIN,
        SERVICE_INSTALL_UPDATES,
        _handle,
        schema=INSTALL_UPDATES_SCHEMA,
        supports_response=SupportsResponse.OPTIONAL,
    )


def _lock(hass: HomeAssistant) -> asyncio.Lock:
    lock: asyncio.Lock | None = hass.data.get(_LOCK_KEY)
    if lock is None:
        lock = hass.data[_LOCK_KEY] = asyncio.Lock()
    return lock


async def async_install_updates(
    hass: HomeAssistant,
    *,
    scope: str,
    backup: bool = True,
    allow_major: bool = False,
    restart: bool = False,
) -> dict[str, Any]:
    """Install the pending updates of one scope and report what happened."""
    if not hass.config_entries.async_loaded_entries(DOMAIN):
        raise ServiceValidationError("MMH Monitor não está configurado")
    lock = _lock(hass)
    if lock.locked():
        raise HomeAssistantError("Já existe uma instalação de atualizações em andamento")
    async with lock:
        return await _async_install(hass, scope, backup, allow_major, restart)


async def _async_install(
    hass: HomeAssistant, scope: str, backup: bool, allow_major: bool, restart: bool
) -> dict[str, Any]:
    candidates = [u for u in managed_updates(hass) if u.scope == scope and u.pending]
    result: dict[str, Any] = {
        "scope": scope,
        "instaladas": [],
        "iniciadas": [],
        "ignoradas": [],
        "falhas": [],
        "backup": None,
        "reinicio_necessario": False,
        "reiniciando": False,
    }

    to_install: list[ManagedUpdate] = []
    for update in candidates:
        if update.in_progress:
            result["ignoradas"].append(_item(update, "instalação já em andamento"))
        elif not allow_major and is_major(scope, update.installed, update.latest):
            result["ignoradas"].append(
                _item(update, "versão principal: use allow_major para instalar")
            )
        else:
            to_install.append(update)

    if not to_install:
        result["mensagem"] = "Nada para instalar"
        return result

    if scope == SCOPE_MMH:
        await _async_install_mmh(hass, to_install, backup, restart, result)
    else:
        await _async_start_system_update(hass, to_install[0], backup, result)
    result["mensagem"] = _summary(result)
    _LOGGER.info("install_updates(%s): %s", scope, result["mensagem"])
    return result


async def _async_install_mmh(
    hass: HomeAssistant,
    updates: list[ManagedUpdate],
    backup: bool,
    restart: bool,
    result: dict[str, Any],
) -> None:
    """Install HACS updates in sequence; they do not restart anything."""
    if backup:
        result["backup"] = await _async_full_backup(hass)
        if result["backup"] == "falhou":
            result["falhas"].append({"entity_id": None, "erro": "backup falhou"})
            return

    for update in updates:
        try:
            async with asyncio.timeout(INSTALL_TIMEOUT):
                await hass.services.async_call(
                    "update",
                    "install",
                    {"entity_id": update.entity_id},
                    blocking=True,
                )
        except Exception as err:  # noqa: BLE001 - report and go on with the next
            _LOGGER.warning("Failed to install %s: %s", update.entity_id, err)
            result["falhas"].append({**_item(update), "erro": str(err) or type(err).__name__})
            continue
        result["instaladas"].append(_item(update))
        if update.integration:
            result["reinicio_necessario"] = True

    if restart and result["reinicio_necessario"]:
        # Not blocking: the restart stops this very service call.
        await hass.services.async_call("homeassistant", "restart", blocking=False)
        result["reiniciando"] = True


async def _async_start_system_update(
    hass: HomeAssistant, update: ManagedUpdate, backup: bool, result: dict[str, Any]
) -> None:
    """Start a Core or OS update. The Supervisor makes the backup and restarts."""
    data: dict[str, Any] = {"entity_id": update.entity_id}
    if backup:
        data["backup"] = True
        result["backup"] = "feito pelo Supervisor antes de atualizar"
    # Not blocking: the update restarts Home Assistant or the host, so the
    # call would never return. Errors are logged by the update integration.
    await hass.services.async_call("update", "install", data, blocking=False)
    result["iniciadas"].append(_item(update))
    result["reinicio_necessario"] = True
    result["reiniciando"] = True


async def _async_full_backup(hass: HomeAssistant) -> str:
    """Make a full backup before installing MMH components."""
    if not hass.services.has_service("hassio", "backup_full"):
        return "indisponível (sem Supervisor)"
    name = f"MMH antes de atualizar {dt_util.now().strftime('%Y-%m-%d %H:%M')}"
    try:
        async with asyncio.timeout(BACKUP_TIMEOUT):
            await hass.services.async_call(
                "hassio", "backup_full", {"name": name}, blocking=True
            )
    except Exception as err:  # noqa: BLE001 - never install without the backup
        _LOGGER.warning("Backup before installing updates failed: %s", err)
        return "falhou"
    return name


def _item(update: ManagedUpdate, motivo: str | None = None) -> dict[str, Any]:
    item: dict[str, Any] = {
        "entity_id": update.entity_id,
        "nome": update.name,
        "de": update.installed,
        "para": update.latest,
    }
    if motivo:
        item["motivo"] = motivo
    return item


def _summary(result: dict[str, Any]) -> str:
    parts = []
    if result["instaladas"]:
        parts.append(
            "Instaladas: " + ", ".join(f"{i['nome']} {i['para']}" for i in result["instaladas"])
        )
    if result["iniciadas"]:
        parts.append(
            "Iniciada: " + ", ".join(f"{i['nome']} {i['para']}" for i in result["iniciadas"])
        )
    if result["falhas"]:
        parts.append(f"{len(result['falhas'])} falha(s)")
    if result["ignoradas"]:
        parts.append(f"{len(result['ignoradas'])} ignorada(s)")
    if result["scope"] == SCOPE_MMH and result["reinicio_necessario"]:
        parts.append(
            "reiniciando o HA" if result["reiniciando"] else "reinício do HA necessário"
        )
    if result["scope"] in (SCOPE_CORE, SCOPE_OS) and result["iniciadas"]:
        parts.append("o sistema vai reiniciar sozinho")
    return "; ".join(parts) or "Nada para instalar"
