"""The stored outcome of the last ``install_updates`` run.

Kept in ``hass.data`` and on disk, so ``sensor.mmh_updates`` shows it also
after the restart that Core and OS updates cause. Core and OS runs are started
and then finished by the Supervisor while Home Assistant restarts, so they are
closed here once the installed version reaches the target version.
"""

from __future__ import annotations

from datetime import timedelta
from typing import Any

from homeassistant.core import HomeAssistant
from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util

from .const import DOMAIN, LAST_INSTALL_KEY

STORAGE_VERSION = 1
_STORE_KEY = f"{DOMAIN}_install_store"

STATUS_RUNNING = "em_andamento"
STATUS_DONE = "concluida"
STATUS_FAILED = "falhou"

#: A Core/OS run still without the new version after this long has failed.
SYSTEM_UPDATE_DEADLINE = timedelta(hours=2)


def _store(hass: HomeAssistant) -> Store[dict[str, Any]]:
    store: Store[dict[str, Any]] | None = hass.data.get(_STORE_KEY)
    if store is None:
        store = hass.data[_STORE_KEY] = Store(
            hass, STORAGE_VERSION, f"{DOMAIN}.last_install"
        )
    return store


async def async_load(hass: HomeAssistant) -> None:
    """Load the last installation into hass.data."""
    last = await _store(hass).async_load()
    if last and last.get("status") == STATUS_RUNNING and last.get("scope") == "mmh":
        # Home Assistant stopped before the run finished.
        last["status"] = STATUS_FAILED
        last["mensagem"] = "Interrompida: o Home Assistant reiniciou antes do fim"
    hass.data[LAST_INSTALL_KEY] = last


async def async_record(hass: HomeAssistant, result: dict[str, Any]) -> None:
    """Keep an installation outcome in memory and on disk."""
    record = {k: v for k, v in result.items() if k != "planejadas"}
    hass.data[LAST_INSTALL_KEY] = record
    await _store(hass).async_save(record)


def reconcile_system_install(
    hass: HomeAssistant, installed: dict[str, str | None]
) -> dict[str, Any] | None:
    """Close a Core/OS run once its version is in place (or it took too long).

    ``installed`` maps entity_id to the installed version now. Returns the
    record, updated in place; saving is scheduled when it changed.
    """
    record: dict[str, Any] | None = hass.data.get(LAST_INSTALL_KEY)
    if (
        not record
        or record.get("scope") not in ("core", "os")
        or record.get("status") != STATUS_RUNNING
    ):
        return record
    started = record.get("iniciadas") or []
    if not started:
        return record
    target = started[0]
    now = installed.get(target.get("entity_id"))
    if now is not None and now == target.get("para"):
        record["status"] = STATUS_DONE
        record["mensagem"] = f"{target.get('nome')} {now} instalado"
    else:
        begun = dt_util.parse_datetime(record.get("inicio") or "")
        if begun is None or dt_util.utcnow() - begun < SYSTEM_UPDATE_DEADLINE:
            return record
        record["status"] = STATUS_FAILED
        record["mensagem"] = (
            f"{target.get('nome')} continua em {now} depois de "
            f"{int(SYSTEM_UPDATE_DEADLINE.total_seconds() // 3600)} h; "
            f"a atualização para {target.get('para')} não terminou"
        )
    record["fim"] = dt_util.utcnow().isoformat()
    _store(hass).async_delay_save(lambda: record, 0)
    return record
