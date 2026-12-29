"""Before this repository was public, every device had an entry of its own."""

from homeassistant.config_entries import ConfigEntryDisabler
from homeassistant.const import CONF_DEVICE_ID, CONF_URL
from homeassistant.helpers import device_registry as dr, entity_registry as er
from homeassistant.setup import async_setup_component
import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry

from conftest import NODE, URL
from custom_components.esphome_attestation.const import CONF_INTERVAL, CONF_NODE, DOMAIN

KEYS = {"trusted": "binary_sensor", "status": "sensor", "last_check": "sensor", "check_now": "button"}


@pytest.fixture
def old_entry(hass, device):
    """Adds an entry like the old versions did, with entities the user has renamed."""

    def add(node, url=URL, interval=15, **extra):
        esphome = hass.config_entries.async_get_entry(device.config_entry_id)
        mac = {(dr.CONNECTION_NETWORK_MAC, f"aa:bb:cc:dd:ee:{len(node):02x}")}
        owner = device
        if node != NODE:
            owner = dr.async_get(hass).async_get_or_create(config_entry_id=esphome.entry_id, connections=mac, name=node)
        entry = MockConfigEntry(
            domain=DOMAIN, version=1, title=node, unique_id=owner.id, data={CONF_DEVICE_ID: owner.id, CONF_NODE: node},
            options={CONF_URL: url, CONF_INTERVAL: interval}, **extra,
        )  # fmt: skip
        entry.add_to_hass(hass)
        for key, platform in KEYS.items():
            er.async_get(hass).async_get_or_create(
                platform, DOMAIN, f"{entry.entry_id}_{key}", config_entry=entry, device_id=owner.id,
                suggested_object_id=f"mine_{node}_{key}",
            )  # fmt: skip
        return entry

    return add


async def migrate(hass):
    assert await async_setup_component(hass, DOMAIN, {})
    await hass.async_block_till_done()
    return hass.config_entries.async_entries(DOMAIN)


async def test_devices_of_one_verifier_are_merged(hass, old_entry, device, node, verifier):
    first, second = old_entry(NODE), old_entry("kitchen", URL + "/", 5)
    before = {e.entity_id: (e.unique_id, e.device_id) for e in er.async_get(hass).entities.values()}
    (entry,) = await migrate(hass)
    assert (entry.entry_id, entry.version, entry.title, entry.unique_id) == (first.entry_id, 2, URL, None)
    assert (dict(entry.data), entry.options) == ({}, {CONF_URL: URL, CONF_INTERVAL: 5})
    assert {s.subentry_id: s.title for s in entry.subentries.values()} == {
        first.entry_id: NODE, second.entry_id: "kitchen",
    }  # fmt: skip
    entities = er.async_get(hass).entities.values()
    assert {e.entity_id: (e.unique_id, e.device_id) for e in entities} == before
    assert {e.config_entry_id for e in entities} == {entry.entry_id}
    assert all(e.unique_id.startswith(e.config_subentry_id) for e in entities)
    assert hass.states.get(f"binary_sensor.mine_{NODE.replace('-', '_')}_trusted").state == "on"


async def test_different_verifiers_stay_apart(hass, old_entry, node, verifier):
    old_entry(NODE), old_entry("kitchen", "http://other:8080")
    assert [(e.title, len(e.subentries)) for e in await migrate(hass)] == [(URL, 1), ("http://other:8080", 1)]


async def test_disabled_device_is_not_checked_again(hass, old_entry, node, verifier):
    old_entry(NODE, disabled_by=ConfigEntryDisabler.USER), old_entry("kitchen")
    disabled, enabled = await migrate(hass)
    assert (disabled.disabled_by, enabled.disabled_by) == (ConfigEntryDisabler.USER, None)
    assert node.calls == 0


async def test_ignored_and_new_entries_stay(hass, entry, node, verifier):
    ignored = MockConfigEntry(domain=DOMAIN, version=1, source="ignore", unique_id="aa:bb:cc:dd:ee:01")
    ignored.add_to_hass(hass)
    assert await migrate(hass) == [entry, ignored]
    assert (ignored.version, len(entry.subentries)) == (1, 1)
