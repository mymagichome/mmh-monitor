"""The ``mmh_monitor.install_updates`` service.

This is the only action of the integration that changes the site. It installs
the pending updates of one scope at a time:

- ``mmh``: MMH components (HACS), one after another. Optionally restarts Home
  Assistant afterwards, which integrations need to load the new version.
  Before planning, HACS is asked to fetch the latest versions of the MMH
  repositories, so a version published since its last check is installed.
- ``core``: Home Assistant Core. Monthly releases (``.0``) are skipped unless
  ``allow_major`` is set.
- ``os``: Home Assistant Operating System. A new major version is skipped
  unless ``allow_major`` is set.

Pre-releases (beta, rc…) of any scope are skipped unless ``allow_prerelease``
is set.

With ``entity_id`` (scope ``mmh`` only) just that one MMH component is
installed, nothing else; ``version`` pins the version to install (for example
the stable release that follows the beta installed), else the available one.

Core and OS restart Home Assistant (or the host) themselves, so they are
started without waiting and the response says what was started. A backup is
made first unless ``backup`` is false.

With ``background`` the service validates, starts and answers at once; the
work goes on in Home Assistant. Callers with short timeouts (the MMH gateway)
use it so a dropped connection never cancels an installation halfway. The
outcome of the last run is stored and shown in ``sensor.mmh_updates``
(``details.ultima_instalacao``), also after a restart.
"""

from __future__ import annotations

import asyncio
import dataclasses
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
    is_prerelease,
    managed_updates,
)
from .const import DOMAIN
from .hacs_refresh import async_refresh_hacs
from .install_record import (
    STATUS_DONE,
    STATUS_FAILED,
    STATUS_RUNNING,
    async_load,
    async_record,
)

_LOGGER = logging.getLogger(__name__)

SERVICE_INSTALL_UPDATES = "install_updates"
ATTR_SCOPE = "scope"
ATTR_BACKUP = "backup"
ATTR_ALLOW_MAJOR = "allow_major"
ATTR_RESTART = "restart"
ATTR_BACKGROUND = "background"
ATTR_ALLOW_PRERELEASE = "allow_prerelease"
ATTR_ENTITY_ID = "entity_id"
ATTR_VERSION = "version"

# update.install of a single HACS repository downloads a few MB.
INSTALL_TIMEOUT = 600  # seconds
BACKUP_TIMEOUT = 1800  # seconds

INSTALL_UPDATES_SCHEMA = vol.Schema(
    {
        vol.Required(ATTR_SCOPE): vol.In(SCOPES),
        vol.Optional(ATTR_BACKUP, default=True): cv.boolean,
        vol.Optional(ATTR_ALLOW_MAJOR, default=False): cv.boolean,
        vol.Optional(ATTR_RESTART, default=False): cv.boolean,
        vol.Optional(ATTR_BACKGROUND, default=False): cv.boolean,
        vol.Optional(ATTR_ALLOW_PRERELEASE, default=False): cv.boolean,
        vol.Optional(ATTR_ENTITY_ID): cv.entity_domain("update"),
        vol.Optional(ATTR_VERSION): vol.All(cv.string, vol.Length(min=1, max=64)),
    }
)

_LOCK_KEY = f"{DOMAIN}_install_lock"


async def async_setup_services(hass: HomeAssistant) -> None:
    """Register the integration services and load the last installation."""
    await async_load(hass)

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
    background: bool = False,
    allow_prerelease: bool = False,
    entity_id: str | None = None,
    version: str | None = None,
) -> dict[str, Any]:
    """Install the pending updates of one scope and report what happened.

    With ``entity_id`` only that MMH component; ``version`` pins its version.
    """
    if not hass.config_entries.async_loaded_entries(DOMAIN):
        raise ServiceValidationError("MMH Monitor não está configurado")
    if entity_id is not None and scope != SCOPE_MMH:
        raise ServiceValidationError("entity_id só vale com o escopo mmh")
    if version is not None and entity_id is None:
        raise ServiceValidationError("version exige entity_id")
    lock = _lock(hass)
    if lock.locked():
        raise HomeAssistantError("Já existe uma instalação de atualizações em andamento")
    await lock.acquire()

    try:
        hacs_status: str | None = None
        if scope == SCOPE_MMH:
            hacs_status = await async_refresh_hacs(
                hass,
                [entity_id]
                if entity_id
                else [u.entity_id for u in managed_updates(hass) if u.scope == SCOPE_MMH],
            )
        result, to_install = _plan(
            hass, scope, allow_major, allow_prerelease, entity_id, version
        )
    except BaseException:
        lock.release()
        raise
    if hacs_status is not None:
        result["hacs_atualizado"] = hacs_status
    if not to_install:
        lock.release()
        result["mensagem"] = "Nada para instalar"
        return result

    result["inicio"] = dt_util.utcnow().isoformat()
    result["status"] = STATUS_RUNNING
    if not background:
        try:
            return await _async_run(hass, result, to_install, backup, restart, version)
        finally:
            lock.release()

    await async_record(hass, result)
    hass.async_create_background_task(
        _async_run_and_release(
            hass, lock, dict(result), to_install, backup, restart, version
        ),
        f"{DOMAIN} install_updates {scope}",
    )
    names = ", ".join(f"{u.name} {u.latest}" for u in to_install)
    return {
        **result,
        "planejadas": [_item(u) for u in to_install],
        "mensagem": f"Instalação iniciada em segundo plano: {names}",
    }


async def _async_run_and_release(
    hass: HomeAssistant,
    lock: asyncio.Lock,
    result: dict[str, Any],
    to_install: list[ManagedUpdate],
    backup: bool,
    restart: bool,
    version: str | None = None,
) -> None:
    try:
        await _async_run(hass, result, to_install, backup, restart, version)
    finally:
        lock.release()


async def _async_run(
    hass: HomeAssistant,
    result: dict[str, Any],
    to_install: list[ManagedUpdate],
    backup: bool,
    restart: bool,
    version: str | None = None,
) -> dict[str, Any]:
    """Execute a plan, record the outcome and refresh the sensors."""
    try:
        if result["scope"] == SCOPE_MMH:
            await _async_install_mmh(hass, to_install, backup, restart, result, version)
        else:
            await _async_start_system_update(hass, to_install[0], backup, result)
    except Exception as err:  # noqa: BLE001 - always record the outcome
        _LOGGER.exception("install_updates(%s) failed", result["scope"])
        result["falhas"].append({"entity_id": None, "erro": str(err) or type(err).__name__})
    result["mensagem"] = _summary(result)
    result["fim"] = dt_util.utcnow().isoformat()
    if result["falhas"] and not (result["instaladas"] or result["iniciadas"]):
        result["status"] = STATUS_FAILED
    elif result["scope"] == SCOPE_MMH:
        result["status"] = STATUS_DONE
    # Core and OS stay "em_andamento": the Supervisor finishes them after
    # Home Assistant restarts. Compare the versions in sensor.mmh_updates.
    _LOGGER.info("install_updates(%s): %s", result["scope"], result["mensagem"])
    await async_record(hass, result)
    for entry in hass.config_entries.async_loaded_entries(DOMAIN):
        await entry.runtime_data.async_request_refresh()
    if result["scope"] == SCOPE_MMH and result["reiniciando"]:
        # Not blocking: the restart stops this very service call.
        await hass.services.async_call("homeassistant", "restart", blocking=False)
    return result


def _plan(
    hass: HomeAssistant,
    scope: str,
    allow_major: bool,
    allow_prerelease: bool,
    entity_id: str | None = None,
    version: str | None = None,
) -> tuple[dict[str, Any], list[ManagedUpdate]]:
    managed = [u for u in managed_updates(hass) if u.scope == scope]
    if entity_id is not None:
        managed = [u for u in managed if u.entity_id == entity_id]
        if not managed:
            raise ServiceValidationError(f"{entity_id} não é um componente MMH deste site")
        if version is not None:
            # The pinned version replaces the available one.
            managed = [
                dataclasses.replace(
                    u,
                    latest=version,
                    pending=u.installed != version,
                    prerelease=is_prerelease(version),
                )
                for u in managed
            ]
    candidates = [u for u in managed if u.pending]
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
    if entity_id is not None:
        result["entity_id"] = entity_id
    if version is not None:
        result["versao"] = version

    to_install: list[ManagedUpdate] = []
    for update in candidates:
        if update.in_progress:
            result["ignoradas"].append(_item(update, "instalação já em andamento"))
        elif not allow_major and is_major(scope, update.installed, update.latest):
            result["ignoradas"].append(
                _item(update, "versão principal: use allow_major para instalar")
            )
        elif not allow_prerelease and update.prerelease:
            result["ignoradas"].append(
                _item(update, "versão beta: use allow_prerelease para instalar")
            )
        else:
            to_install.append(update)
    return result, to_install


async def _async_install_mmh(
    hass: HomeAssistant,
    updates: list[ManagedUpdate],
    backup: bool,
    restart: bool,
    result: dict[str, Any],
    version: str | None = None,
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
                data: dict[str, Any] = {"entity_id": update.entity_id}
                if version is not None:
                    data["version"] = version
                await hass.services.async_call("update", "install", data, blocking=True)
        except Exception as err:  # noqa: BLE001 - report and go on with the next
            _LOGGER.warning("Failed to install %s: %s", update.entity_id, err)
            result["falhas"].append({**_item(update), "erro": str(err) or type(err).__name__})
            continue
        result["instaladas"].append(_item(update))
        if update.integration:
            result["reinicio_necessario"] = True

    # A version newer than the one just installed (published meanwhile).
    newer = [
        u
        for u in managed_updates(hass)
        if u.pending and any(i["entity_id"] == u.entity_id for i in result["instaladas"])
    ]
    if newer:
        result["novas_versoes"] = [
            {"entity_id": u.entity_id, "nome": u.name, "instalada": u.installed, "disponivel": u.latest}
            for u in newer
        ]

    # The restart itself happens in _async_run, after the outcome is saved.
    result["reiniciando"] = restart and result["reinicio_necessario"]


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
    if result.get("novas_versoes"):
        parts.append(
            "já há versão mais nova: "
            + ", ".join(f"{n['nome']} {n['disponivel']}" for n in result["novas_versoes"])
        )
    if result["scope"] == SCOPE_MMH and result["reinicio_necessario"]:
        parts.append(
            "reiniciando o HA" if result["reiniciando"] else "reinício do HA necessário"
        )
    if result["scope"] in (SCOPE_CORE, SCOPE_OS) and result["iniciadas"]:
        parts.append("o sistema vai reiniciar sozinho")
    return "; ".join(parts) or "Nada para instalar"
