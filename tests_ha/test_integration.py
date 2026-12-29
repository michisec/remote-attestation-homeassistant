import asyncio
from datetime import timedelta
import json
from pathlib import Path
from unittest.mock import patch

from homeassistant.core import CoreState
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import device_registry as dr, entity_registry as er
from homeassistant.util import dt as dt_util
import pytest
from pytest_homeassistant_custom_component.common import async_fire_time_changed

from conftest import NODE, URL
from custom_components.esphome_attestation import coordinator as module
from custom_components.esphome_attestation.const import DOMAIN

ROOT = Path(__file__).parent.parent / "custom_components" / DOMAIN


async def setup(hass, entry):
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()


def states(hass):
    """States by key instead of entity ID, which depends on the language."""
    registry = er.async_get(hass)
    out = {}
    for e in registry.entities.values():
        if e.platform == DOMAIN:
            out[e.unique_id.split("_", 1)[1]] = hass.states.get(e.entity_id)
    return out


async def press(hass):
    button = states(hass)["check_now"].entity_id
    await hass.services.async_call("button", "press", {"entity_id": button}, blocking=True)
    await hass.async_block_till_done()


async def test_trusted(hass, entry, node, verifier):
    await setup(hass, entry)
    s = states(hass)
    assert set(s) == {"trusted", "status", "last_check", "check_now"}
    assert s["trusted"].state == "on"
    assert s["status"].state == "trusted"
    assert s["status"].attributes["firmware_version"] == "1.2"
    assert s["last_check"].state == "2026-12-27T12:00:00+00:00"
    assert node.calls == 1


async def test_requests_to_verifier(hass, entry, node, verifier, aioclient_mock):
    await setup(hass, entry)
    bodies = [(str(call[1]), call[2]) for call in aioclient_mock.mock_calls]
    assert bodies == [
        (f"{URL}/challenge", {"device_id": NODE}),
        (f"{URL}/verify", {"device_id": NODE, "token": "dG9rZW4="}),
    ]


@pytest.mark.parametrize("result", ["warning", "untrusted"])
async def test_not_trusted(hass, entry, node, verifier, result):
    verifier(
        result, [{"code": "a", "level": result, "text": "Reason A"}, {"code": "b", "level": result, "text": "Reason B"}]
    )
    await setup(hass, entry)
    s = states(hass)
    assert s["trusted"].state == "off"
    assert s["status"].state == result
    assert s["status"].attributes["reason"] == "Reason A; Reason B"
    assert s["status"].attributes["reason_codes"] == ["a", "b"]


async def expect_failure(hass, entry, node, verifier, status, breakage):
    """First trusted, then the error: the old result must not stay."""
    await setup(hass, entry)
    assert states(hass)["trusted"].state == "on"
    breakage()
    await press(hass)
    s = states(hass)
    assert s["trusted"].state == "off"
    assert s["status"].state == status
    assert s["status"].attributes["reason"]
    assert s["last_check"].state == "2026-12-27T12:00:00+00:00"  # last real check


async def test_no_answer(hass, entry, node, verifier):
    with patch.object(module, "ANSWER_TIMEOUT", timedelta(milliseconds=50)):
        await expect_failure(hass, entry, node, verifier, "no_response", lambda: setattr(node, "answers", lambda n: []))


@pytest.mark.parametrize("change", [{"nonce": "00" * 32}, {"device_id": "other"}, {"nonce": None}])
async def test_foreign_events_are_ignored(hass, entry, node, verifier, change):
    good = node.answers
    with patch.object(module, "ANSWER_TIMEOUT", timedelta(milliseconds=50)):
        await expect_failure(hass, entry, node, verifier, "no_response",
                             lambda: setattr(node, "answers", lambda n: [good(n)[0] | change]))  # fmt: skip
    # A foreign event before the right one does no harm
    node.answers = lambda n: [good(n)[0] | change, good(n)[0]]
    await press(hass)
    assert states(hass)["trusted"].state == "on"


async def test_device_reports_error(hass, entry, node, verifier):
    good = node.answers
    error = lambda n: [{"device_id": good(n)[0]["device_id"], "nonce": n, "error": "tee_error"}]  # noqa: E731
    await expect_failure(hass, entry, node, verifier, "no_response", lambda: setattr(node, "answers", error))
    assert "tee_error" in states(hass)["status"].attributes["reason"]


async def test_device_offline(hass, entry, node, verifier):
    def offline(_):
        raise HomeAssistantError("Not connected")

    await expect_failure(hass, entry, node, verifier, "no_response", lambda: setattr(node, "answers", offline))


async def test_action_is_gone(hass, entry, node, verifier):
    remove = lambda: hass.services.async_remove("esphome", "wohn_zimmer_attest")  # noqa: E731
    await expect_failure(hass, entry, node, verifier, "no_response", remove)


async def test_verifier_down(hass, entry, node, verifier, aioclient_mock):
    def down():
        aioclient_mock.clear_requests()
        aioclient_mock.post(f"{URL}/challenge", exc=TimeoutError())

    await expect_failure(hass, entry, node, verifier, "verifier_error", down)


async def test_device_not_registered(hass, entry, node, verifier, aioclient_mock):
    def unknown():
        aioclient_mock.clear_requests()
        aioclient_mock.post(f"{URL}/challenge", status=404, json={"error": "device is not registered"})

    await expect_failure(hass, entry, node, verifier, "not_registered", unknown)


@pytest.mark.parametrize(
    "answer", [{"result": "TRUSTED"}, {"result": None}, {"device_id": "other"}, {"result": "no_response"}]
)
async def test_unexpected_verdict_is_never_trusted(hass, entry, node, verifier, answer):
    await expect_failure(hass, entry, node, verifier, "verifier_error", lambda: verifier(**answer))


async def test_periodic_check(hass, entry, node, verifier):
    await setup(hass, entry)
    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(minutes=15, seconds=5))
    await hass.async_block_till_done()
    assert node.calls == 2


async def test_unknown_until_home_assistant_has_started(hass, entry, node, verifier):
    hass.set_state(CoreState.not_running)
    await setup(hass, entry)
    s = states(hass)
    assert node.calls == 0
    assert (s["trusted"].state, s["status"].state, s["last_check"].state) == ("unknown",) * 3
    await hass.async_start()
    await hass.async_block_till_done()
    assert states(hass)["trusted"].state == "on"


async def test_checks_do_not_overlap(hass, entry, node, verifier):
    await setup(hass, entry)
    running = most = 0
    (coordinator,) = entry.runtime_data.values()
    original = coordinator._check

    async def counted():
        nonlocal running, most
        running += 1
        most = max(most, running)
        await asyncio.sleep(0)
        result = await original()
        running -= 1
        return result

    with patch.object(coordinator, "_check", counted):
        await asyncio.gather(*(press(hass) for _ in range(3)))
    assert (most, node.calls) == (1, 4)
    assert states(hass)["trusted"].state == "on"


async def test_entities_belong_to_the_esphome_device(hass, entry, node, device, verifier):
    await setup(hass, entry)
    entities = [e for e in er.async_get(hass).entities.values() if e.platform == DOMAIN]
    assert len(entities) == 4 and {e.device_id for e in entities} == {device.id}


async def test_removed_device(hass, entry, node, device, verifier):
    """Shown like any other error, so that the other devices are still checked."""
    dr.async_get(hass).async_remove_device(device.id)
    await setup(hass, entry)
    s = states(hass)
    assert (s["trusted"].state, s["status"].state) == ("off", "no_response")
    assert "removed" in s["status"].attributes["reason"]


async def test_unload(hass, entry, node, verifier):
    await setup(hass, entry)
    assert await hass.config_entries.async_unload(entry.entry_id)
    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(hours=1))
    await hass.async_block_till_done()
    assert node.calls == 1


def test_translations_are_complete():
    def keys(node, path=""):
        return {path} if isinstance(node, str) else {k for n, v in node.items() for k in keys(v, f"{path}/{n}")}

    de, en = (json.loads((ROOT / "translations" / f"{lang}.json").read_text()) for lang in ("de", "en"))
    assert keys(de) == keys(en)
    assert set(de["entity"]["sensor"]["status"]["state"]) == {s.value for s in module.Status}
