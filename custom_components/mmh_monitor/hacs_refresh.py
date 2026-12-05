"""Ask HACS to fetch the latest versions of some repositories now.

HACS checks GitHub only every few hours, so a version published in between is
not offered yet. This does what the "Update information" button of the HACS
panel does (the ``hacs/repository/refresh`` websocket command), for the
repositories behind the given update entities. HACS internals may change, so
every failure is reported, never raised.
"""

from __future__ import annotations

import asyncio
import logging

from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er

_LOGGER = logging.getLogger(__name__)

HACS_DOMAIN = "hacs"
REFRESH_TIMEOUT = 15  # seconds, all repositories together (the gateway waits 30 s)


async def async_refresh_hacs(hass: HomeAssistant, entity_ids: list[str]) -> str:
    """Refresh the HACS repositories of these update entities.

    Returns "ok", or a short reason in Portuguese when it could not.
    """
    hacs = hass.data.get(HACS_DOMAIN)
    if hacs is None:
        return "HACS não encontrado"
    registry = er.async_get(hass)
    repositories = []
    for entity_id in entity_ids:
        entry = registry.async_get(entity_id)
        if entry is None or entry.platform != HACS_DOMAIN:
            continue
        try:
            repository = hacs.repositories.get_by_id(entry.unique_id)
        except Exception:  # noqa: BLE001 - HACS internals
            repository = None
        if repository is not None:
            repositories.append(repository)
    if not repositories:
        return "nenhum repositório do HACS"

    async def _one(repository) -> None:
        await repository.update_repository(ignore_issues=True, force=True)

    try:
        async with asyncio.timeout(REFRESH_TIMEOUT):
            results = await asyncio.gather(
                *(_one(r) for r in repositories), return_exceptions=True
            )
        await hacs.data.async_write()
        for category in {r.data.category for r in repositories}:
            hacs.coordinators[category].async_update_listeners()
    except Exception as err:  # noqa: BLE001 - HACS internals or network
        _LOGGER.warning("Could not refresh HACS repositories: %s", err)
        return f"falhou ({type(err).__name__})"
    failed = [r for r in results if isinstance(r, BaseException)]
    if failed:
        _LOGGER.warning("Could not refresh %d HACS repositories: %s", len(failed), failed[0])
        return f"falhou em {len(failed)} de {len(repositories)} repositórios"
    return "ok"
