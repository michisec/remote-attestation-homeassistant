from ipaddress import ip_address

from homeassistant.const import CONF_DEVICE_ID, CONF_URL
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.helpers.service_info.zeroconf import ZeroconfServiceInfo
import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry

from conftest import NODE, URL
from custom_components.esphome_attestation.const import CONF_INTERVAL, CONF_NODE, CONF_VERIFIER, DOMAIN

MAC = "aa:bb:cc:dd:ee:ff"
OTHER = "http://other:8080"


@pytest.fixture
def empty(hass):
    """A verifier without devices."""
    entry = MockConfigEntry(domain=DOMAIN, version=2, title=URL, options={CONF_URL: URL, CONF_INTERVAL: 15})
    entry.add_to_hass(hass)
    return entry


def devices(entry):
    return [(sub.title, dict(sub.data), sub.unique_id) for sub in entry.subentries.values()]


def reason(result):
    assert result["type"] is FlowResultType.ABORT
    return result["reason"]


async def add_verifier(hass, url=URL):
    flow = await hass.config_entries.flow.async_init(DOMAIN, context={"source": "user"})
    assert flow["type"] is FlowResultType.FORM and not flow["errors"]
    result = await hass.config_entries.flow.async_configure(flow["flow_id"], {CONF_URL: url, CONF_INTERVAL: 30})
    await hass.async_block_till_done()
    return result


async def add_device(hass, entry, device):
    flows = hass.config_entries.subentries
    flow = await flows.async_init((entry.entry_id, "device"), context={"source": "user"})
    assert flow["type"] is FlowResultType.FORM and not flow["errors"]
    result = await flows.async_configure(flow["flow_id"], {CONF_DEVICE_ID: device.id})
    await hass.async_block_till_done()
    return result


async def test_add_verifier(hass, device, verifier):
    result = await add_verifier(hass, URL + "/")
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert (result["title"], result["data"], result["options"]) == (URL, {}, {CONF_URL: URL, CONF_INTERVAL: 30})
    assert reason(await add_verifier(hass)) == "already_configured"


@pytest.mark.parametrize(
    "answer, url, error",
    [
        ({"status": 404}, URL, "cannot_connect"),  # another server, for example the dashboard
        ({"exc": TimeoutError()}, URL, "cannot_connect"),
        ({"status": 204}, "verifier:8080", "invalid_url"),
    ],
)
async def test_wrong_verifier(hass, device, aioclient_mock, answer, url, error):
    aioclient_mock.get(f"{URL}/healthz", **answer)
    assert (await add_verifier(hass, url))["errors"] == {"base": error}


async def test_add_device(hass, empty, device, node, verifier):
    assert await hass.config_entries.async_setup(empty.entry_id)
    assert (await add_device(hass, empty, device))["type"] is FlowResultType.CREATE_ENTRY
    assert devices(empty) == [(NODE, {CONF_DEVICE_ID: device.id, CONF_NODE: NODE}, device.id)]
    assert node.calls == 1  # checked right away, without a restart
    assert reason(await add_device(hass, empty, device)) == "already_configured"


async def test_device_belongs_to_one_verifier(hass, entry, device, node, verifier):
    other = MockConfigEntry(domain=DOMAIN, version=2, options={CONF_URL: OTHER, CONF_INTERVAL: 15})
    other.add_to_hass(hass)
    assert reason(await add_device(hass, other, device)) == "already_configured"


async def test_device_without_attestation(hass, empty, device, verifier):
    assert (await add_device(hass, empty, device))["errors"] == {"base": "no_attestation"}


@pytest.mark.parametrize(
    "answer, error",
    [
        ({"status": 404, "json": {"error": "x"}}, "not_registered"),
        ({"status": 404, "text": "wrong server"}, "cannot_connect"),
        ({"status": 500, "json": {"error": "x"}}, "cannot_connect"),
        ({"exc": TimeoutError()}, "cannot_connect"),
    ],
)
async def test_verifier_refuses_device(hass, empty, device, node, aioclient_mock, answer, error):
    aioclient_mock.post(f"{URL}/challenge", **answer)
    aioclient_mock.post(f"{URL}/devices/from-identity", status=404)  # an old verifier
    assert (await add_device(hass, empty, device))["errors"] == {"base": error}


async def change_options(hass, entry, url, interval):
    flow = await hass.config_entries.options.async_init(entry.entry_id)
    data = {CONF_URL: url, CONF_INTERVAL: interval}
    result = await hass.config_entries.options.async_configure(flow["flow_id"], data)
    await hass.async_block_till_done()
    return result


async def test_options_apply_to_all_devices(hass, entry, node, verifier, aioclient_mock):
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    aioclient_mock.get(f"{OTHER}/healthz", status=204)
    aioclient_mock.post(f"{OTHER}/challenge", status=404, json={"error": "x"})
    assert (await change_options(hass, entry, OTHER + "/", 5))["type"] is FlowResultType.CREATE_ENTRY
    assert (entry.title, entry.options) == (OTHER, {CONF_URL: OTHER, CONF_INTERVAL: 5})
    (coordinator,) = entry.runtime_data.values()
    assert coordinator.update_interval.total_seconds() == 300
    assert str(aioclient_mock.mock_calls[-1][1]) == f"{OTHER}/challenge"


async def test_options_keep_own_title_and_refuse_errors(hass, entry, node, verifier, aioclient_mock):
    hass.config_entries.async_update_entry(entry, title="Cellar")
    await change_options(hass, entry, URL, 5)
    assert (entry.title, entry.options[CONF_INTERVAL]) == ("Cellar", 5)
    aioclient_mock.get(f"{OTHER}/healthz", exc=TimeoutError())
    assert (await change_options(hass, entry, OTHER, 5))["errors"] == {"base": "cannot_connect"}
    MockConfigEntry(domain=DOMAIN, version=2, options={CONF_URL: OTHER, CONF_INTERVAL: 15}).add_to_hass(hass)
    assert reason(await change_options(hass, entry, OTHER, 5)) == "already_configured"


async def discover(hass, mac="aabbccddeeff"):
    address = ip_address("192.0.2.20")
    info = ZeroconfServiceInfo(
        ip_address=address, ip_addresses=[address], port=6053, hostname=f"{NODE}.local.",
        type="_esphomelib._tcp.local.", name=f"{NODE}._esphomelib._tcp.local.",
        properties={"mac": mac, "attestation": "1"},
    )  # fmt: skip
    return await hass.config_entries.flow.async_init(DOMAIN, context={"source": "zeroconf"}, data=info)


async def confirm(hass, flow, **data):
    result = await hass.config_entries.flow.async_configure(flow["flow_id"], data)
    await hass.async_block_till_done()
    return result


FIRST = {CONF_URL: URL, CONF_INTERVAL: 30}


def esphome_mac(hass, device):
    """The ESPHome integration identifies its entry by the MAC address."""
    hass.config_entries.async_update_entry(hass.config_entries.async_get_entry(device.config_entry_id), unique_id=MAC)


async def test_discovery_with_first_verifier(hass, device, node, verifier):
    esphome_mac(hass, device)
    flow = await discover(hass)
    assert (flow["type"], flow["step_id"], flow["errors"]) == (FlowResultType.FORM, "discovery_verifier", {})
    assert flow["description_placeholders"] == {"name": NODE}
    result = await confirm(hass, flow, **FIRST)
    assert result["type"] is FlowResultType.CREATE_ENTRY
    entry = result["result"]
    assert (entry.title, entry.unique_id, entry.options) == (URL, None, FIRST)
    assert devices(entry) == [(NODE, {CONF_DEVICE_ID: device.id, CONF_NODE: NODE}, device.id)]
    assert node.calls == 1
    assert reason(await discover(hass)) == "already_configured"


async def test_discovery_needs_no_address_later(hass, empty, device, node, verifier):
    assert await hass.config_entries.async_setup(empty.entry_id)
    esphome_mac(hass, device)
    flow = await discover(hass)
    assert (flow["step_id"], flow["data_schema"].schema) == ("discovery_confirm", {})
    assert reason(await confirm(hass, flow)) == "device_added"
    assert devices(empty) == [(NODE, {CONF_DEVICE_ID: device.id, CONF_NODE: NODE}, device.id)]
    assert node.calls == 1


async def test_discovery_with_several_verifiers(hass, empty, device, node, verifier, aioclient_mock):
    other = MockConfigEntry(domain=DOMAIN, version=2, title=OTHER, options={CONF_URL: OTHER, CONF_INTERVAL: 15})
    other.add_to_hass(hass)
    aioclient_mock.post(f"{OTHER}/challenge", json={"nonce": "ab" * 32})
    esphome_mac(hass, device)
    flow = await discover(hass)
    assert reason(await confirm(hass, flow, **{CONF_VERIFIER: other.entry_id})) == "device_added"
    assert (len(empty.subentries), len(other.subentries)) == (0, 1)


async def test_verifier_added_while_dialog_is_open(hass, device, node, verifier):
    esphome_mac(hass, device)
    flow = await discover(hass)
    entry = (await add_verifier(hass))["result"]
    assert reason(await confirm(hass, flow, **FIRST)) == "device_added"
    assert hass.config_entries.async_entries(DOMAIN) == [entry] and len(entry.subentries) == 1


async def test_discovery_before_esphome(hass, device, node, verifier):
    flow = await discover(hass)
    assert (await confirm(hass, flow, **FIRST))["errors"] == {"base": "not_in_esphome"}
    esphome_mac(hass, device)
    assert (await confirm(hass, flow, **FIRST))["type"] is FlowResultType.CREATE_ENTRY


async def test_discovery_errors(hass, empty, device, aioclient_mock):
    esphome_mac(hass, device)
    flow = await discover(hass)
    assert (await confirm(hass, flow))["errors"] == {"base": "no_attestation"}
    hass.services.async_register("esphome", "wohn_zimmer_attest", lambda call: None)
    aioclient_mock.post(f"{URL}/challenge", status=404, json={"error": "x"})
    aioclient_mock.post(f"{URL}/devices/from-identity", status=404)  # an old verifier
    assert (await confirm(hass, flow))["errors"] == {"base": "not_registered"}


async def test_add_by_hand_while_discovered(hass, empty, device, node, verifier):
    esphome_mac(hass, device)
    flow = await discover(hass)
    assert (await add_device(hass, empty, device))["type"] is FlowResultType.CREATE_ENTRY
    assert reason(await confirm(hass, flow)) == "already_configured"
    assert len(empty.subentries) == 1


async def test_ignored_discovery(hass, device):
    MockConfigEntry(domain=DOMAIN, source="ignore", unique_id=MAC).add_to_hass(hass)
    assert reason(await discover(hass)) == "already_configured"
