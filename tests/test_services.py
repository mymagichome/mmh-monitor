"""Tests for the install_updates service."""

from __future__ import annotations

import asyncio
from typing import Any

import pytest
from homeassistant.core import HomeAssistant, ServiceCall
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
    async_mock_service,
)
from pytest_homeassistant_custom_component.test_util.aiohttp import AiohttpClientMocker

from custom_components.mmh_monitor import services as services_mod
from custom_components.mmh_monitor.const import DOMAIN, LAST_INSTALL_KEY
from custom_components.mmh_monitor.services import SERVICE_INSTALL_UPDATES

from .conftest import INFLUX_WRITE, KUMA_URL

MMH_CORE = {
    "friendly_name": "MMH Core",
    "installed_version": "v0.6.1",
    "latest_version": "v0.7.4",
    "release_url": "https://github.com/mymagichome/mmh-core-dist/releases/tag/v0.7.4",
    "entity_picture": "/api/brands/integration/mmh_core/icon.png",
}
MMH_CARDS = {
    "friendly_name": "MMH Cards",
    "installed_version": "v0.64.1",
    "latest_version": "v0.64.2",
    "release_url": "https://github.com/mymagichome/mmh-cards-dist/releases/tag/v0.64.2",
}
ALARMO = {
    "friendly_name": "Alarmo",
    "installed_version": "v1.10.19",
    "latest_version": "v1.10.20",
    "release_url": "https://github.com/nielsfaber/alarmo/releases/tag/v1.10.20",
}
CORE = {"title": "Home Assistant Core", "installed_version": "2026.11.3"}
OS = {"title": "Home Assistant Operating System", "installed_version": "18.4"}


@pytest.fixture
async def loaded(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker, config_entry: MockConfigEntry
) -> MockConfigEntry:
    """The integration set up on a site."""
    aioclient_mock.post(INFLUX_WRITE, status=204)
    aioclient_mock.get(KUMA_URL, json={"ok": True})
    config_entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(config_entry.entry_id)
    await hass.async_block_till_done()
    return config_entry


async def _call(hass: HomeAssistant, **data: Any) -> dict[str, Any]:
    return await hass.services.async_call(
        DOMAIN, SERVICE_INSTALL_UPDATES, data, blocking=True, return_response=True
    )


@pytest.mark.usefixtures("loaded")
async def test_mmh_installs_only_mmh_after_backup(hass: HomeAssistant) -> None:
    """MMH scope backs up, installs MMH components only and does not restart."""
    hass.states.async_set("update.mmh_core", "on", MMH_CORE)
    hass.states.async_set("update.mmh_cards", "on", MMH_CARDS)
    hass.states.async_set("update.alarmo_update", "on", ALARMO)
    hass.states.async_set("update.home_assistant_core_update", "on", {**CORE, "latest_version": "2026.11.4"})
    backups = async_mock_service(hass, "hassio", "backup_full")
    installs = async_mock_service(hass, "update", "install")
    restarts = async_mock_service(hass, "homeassistant", "restart")

    result = await _call(hass, scope="mmh")

    assert len(backups) == 1
    assert [c.data["entity_id"] for c in installs] == ["update.mmh_cards", "update.mmh_core"]
    assert [i["entity_id"] for i in result["instaladas"]] == ["update.mmh_cards", "update.mmh_core"]
    assert result["backup"].startswith("MMH antes de atualizar")
    assert result["reinicio_necessario"] is True
    assert result["reiniciando"] is False
    assert restarts == []
    assert "reinício do HA necessário" in result["mensagem"]


@pytest.mark.usefixtures("loaded")
async def test_mmh_restart_on_request(hass: HomeAssistant) -> None:
    """With restart, HA restarts when an MMH integration was updated."""
    hass.states.async_set("update.mmh_core", "on", MMH_CORE)
    async_mock_service(hass, "update", "install")
    restarts = async_mock_service(hass, "homeassistant", "restart")

    result = await _call(hass, scope="mmh", backup=False, restart=True)
    await hass.async_block_till_done()

    assert result["backup"] is None
    assert result["reiniciando"] is True
    assert len(restarts) == 1


@pytest.mark.usefixtures("loaded")
async def test_mmh_cards_do_not_need_restart(hass: HomeAssistant) -> None:
    """Cards are frontend files: no restart even when asked."""
    hass.states.async_set("update.mmh_cards", "on", MMH_CARDS)
    async_mock_service(hass, "update", "install")
    restarts = async_mock_service(hass, "homeassistant", "restart")

    result = await _call(hass, scope="mmh", backup=False, restart=True)

    assert result["reinicio_necessario"] is False
    assert restarts == []


@pytest.mark.usefixtures("loaded")
async def test_backup_failure_stops_install(hass: HomeAssistant) -> None:
    """Nothing is installed when the backup fails."""
    hass.states.async_set("update.mmh_core", "on", MMH_CORE)

    async def _fail(call: ServiceCall) -> None:
        raise HomeAssistantError("no space")

    hass.services.async_register("hassio", "backup_full", _fail)
    installs = async_mock_service(hass, "update", "install")

    result = await _call(hass, scope="mmh")

    assert result["backup"] == "falhou"
    assert installs == []
    assert result["instaladas"] == []


@pytest.mark.usefixtures("loaded")
async def test_install_failure_is_reported(hass: HomeAssistant) -> None:
    """A failed install is reported and the others still run."""
    hass.states.async_set("update.mmh_core", "on", MMH_CORE)
    hass.states.async_set("update.mmh_cards", "on", MMH_CARDS)
    calls: list[str] = []

    async def _install(call: ServiceCall) -> None:
        calls.append(call.data["entity_id"])
        if call.data["entity_id"] == "update.mmh_cards":
            raise HomeAssistantError("download failed")

    hass.services.async_register("update", "install", _install)

    result = await _call(hass, scope="mmh", backup=False)

    assert calls == ["update.mmh_cards", "update.mmh_core"]
    assert [f["entity_id"] for f in result["falhas"]] == ["update.mmh_cards"]
    assert [i["entity_id"] for i in result["instaladas"]] == ["update.mmh_core"]


@pytest.mark.usefixtures("loaded")
async def test_core_major_is_skipped_by_default(hass: HomeAssistant) -> None:
    """A monthly Core release needs allow_major."""
    hass.states.async_set("update.home_assistant_core_update", "on", {**CORE, "latest_version": "2026.12.0"})
    installs = async_mock_service(hass, "update", "install")

    result = await _call(hass, scope="core")
    assert installs == []
    assert result["mensagem"] == "Nada para instalar"
    assert "allow_major" in result["ignoradas"][0]["motivo"]

    result = await _call(hass, scope="core", allow_major=True)
    await hass.async_block_till_done()
    assert len(installs) == 1
    assert installs[0].data == {"entity_id": "update.home_assistant_core_update", "backup": True}
    assert result["iniciadas"][0]["para"] == "2026.12.0"


@pytest.mark.usefixtures("loaded")
async def test_os_patch_installs_with_backup(hass: HomeAssistant) -> None:
    """An OS patch release is started with the Supervisor backup."""
    hass.states.async_set(
        "update.home_assistant_operating_system_update", "on", {**OS, "latest_version": "18.5"}
    )
    installs = async_mock_service(hass, "update", "install")

    result = await _call(hass, scope="os", backup=False)
    await hass.async_block_till_done()

    assert installs[0].data == {"entity_id": "update.home_assistant_operating_system_update"}
    assert result["reiniciando"] is True


@pytest.mark.usefixtures("loaded")
async def test_nothing_pending(hass: HomeAssistant) -> None:
    """Without pending updates nothing runs."""
    hass.states.async_set("update.mmh_core", "off", MMH_CORE)
    installs = async_mock_service(hass, "update", "install")
    result = await _call(hass, scope="mmh")
    assert installs == []
    assert result["mensagem"] == "Nada para instalar"


async def test_requires_loaded_entry(hass: HomeAssistant, config_entry: MockConfigEntry) -> None:
    """The service refuses to run without a loaded MMH Monitor."""
    with pytest.raises(ServiceValidationError):
        await services_mod.async_install_updates(hass, scope="mmh")


@pytest.mark.usefixtures("loaded")
async def test_concurrent_calls_are_refused(hass: HomeAssistant) -> None:
    """Only one installation runs at a time."""
    lock = services_mod._lock(hass)
    await lock.acquire()
    try:
        with pytest.raises(HomeAssistantError, match="em andamento"):
            await _call(hass, scope="mmh")
    finally:
        lock.release()


@pytest.mark.usefixtures("loaded")
async def test_invalid_scope(hass: HomeAssistant) -> None:
    """Only the known scopes are accepted."""
    with pytest.raises(Exception):  # noqa: B017 - voluptuous error type varies
        await _call(hass, scope="addons")


@pytest.mark.usefixtures("loaded")
async def test_background_answers_at_once_and_records(hass: HomeAssistant) -> None:
    """In background the call returns before installing; the outcome is stored."""
    hass.states.async_set("update.mmh_cards", "on", MMH_CARDS)
    installs = async_mock_service(hass, "update", "install")

    result = await _call(hass, scope="mmh", backup=False, background=True)
    assert result["status"] == "em_andamento"
    assert result["mensagem"].startswith("Instalação iniciada em segundo plano")
    assert [p["entity_id"] for p in result["planejadas"]] == ["update.mmh_cards"]

    await hass.async_block_till_done()
    assert len(installs) == 1
    last = hass.data[LAST_INSTALL_KEY]
    assert last["status"] == "concluida"
    assert [i["entity_id"] for i in last["instaladas"]] == ["update.mmh_cards"]
    assert last["fim"] >= last["inicio"]
    assert not services_mod._lock(hass).locked()

    # The sensor shows it after the refresh requested at the end.
    attrs = hass.states.get("sensor.mmh_updates").attributes
    assert attrs["details"]["ultima_instalacao"]["status"] == "concluida"


@pytest.mark.usefixtures("loaded")
async def test_background_blocks_a_second_call(hass: HomeAssistant) -> None:
    """While a background run is going, another call is refused."""
    hass.states.async_set("update.mmh_cards", "on", MMH_CARDS)
    release = asyncio.Event()

    async def _slow(call: ServiceCall) -> None:
        await release.wait()

    hass.services.async_register("update", "install", _slow)
    await _call(hass, scope="mmh", backup=False, background=True)
    await asyncio.sleep(0)
    with pytest.raises(HomeAssistantError, match="em andamento"):
        await _call(hass, scope="mmh", backup=False)
    release.set()
    await hass.async_block_till_done()
    assert not services_mod._lock(hass).locked()


@pytest.mark.usefixtures("loaded")
async def test_restart_happens_after_recording(hass: HomeAssistant) -> None:
    """The outcome is saved before Home Assistant is asked to restart."""
    hass.states.async_set("update.mmh_core", "on", MMH_CORE)
    async_mock_service(hass, "update", "install")
    seen: list[Any] = []

    async def _restart(call: ServiceCall) -> None:
        seen.append(hass.data[LAST_INSTALL_KEY]["status"])

    hass.services.async_register("homeassistant", "restart", _restart)
    await _call(hass, scope="mmh", backup=False, restart=True)
    await hass.async_block_till_done()
    assert seen == ["concluida"]


async def test_interrupted_run_is_marked_after_restart(
    hass: HomeAssistant,
    hass_storage: dict[str, Any],
    aioclient_mock: AiohttpClientMocker,
    config_entry: MockConfigEntry,
) -> None:
    """An MMH run still in progress when HA stopped is shown as failed."""
    hass_storage[f"{DOMAIN}.last_install"] = {
        "version": 1,
        "key": f"{DOMAIN}.last_install",
        "data": {"scope": "mmh", "status": "em_andamento", "instaladas": []},
    }
    aioclient_mock.post(INFLUX_WRITE, status=204)
    aioclient_mock.get(KUMA_URL, json={"ok": True})
    config_entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(config_entry.entry_id)
    await hass.async_block_till_done()

    last = hass.data[LAST_INSTALL_KEY]
    assert last["status"] == "falhou"
    assert "reiniciou" in last["mensagem"]
