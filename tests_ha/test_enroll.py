"""Enrolling a device from Home Assistant. The rules of the verifier are tested in its own repository."""

from homeassistant.const import CONF_DEVICE_ID, CONF_URL
from homeassistant.data_entry_flow import FlowResultType
import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry
from pytest_homeassistant_custom_component.test_util.aiohttp import AiohttpClientMockResponse
from test_config_flow import FIRST, confirm, devices, discover, esphome_mac, reason

from conftest import NODE, NONCE, URL
from custom_components.esphome_attestation.const import (
    CONF_ADMIN_TOKEN,
    CONF_INTERVAL,
    CONF_NODE,
    CONF_REPLACE,
    DOMAIN,
)

ADMIN = "test-admin-token-1234"
TOKEN = {CONF_ADMIN_TOKEN: ADMIN}


class FakeVerifier:
    """Keeps the key and the firmware of one device."""

    def __init__(self, mock):
        self.key = None
        self.firmware = False
        self.failures = {}  # path -> status
        self.requests = []
        mock.get(f"{URL}/healthz", status=204)
        for path in ("/challenge", "/verify", "/devices/from-identity", "/reference-values/from-device"):
            mock.post(URL + path, side_effect=self.answer)

    async def answer(self, method, url, data):
        status, body = self.handle(url.path, data)
        return AiohttpClientMockResponse(method, url, status=status, json=body)

    def handle(self, path, data):
        self.requests.append((path, data))
        if status := self.failures.get(path):
            return status, {"error": "the reason"}
        if path == "/devices/from-identity":
            if not data:
                return 401, {"error": "admin token is missing or wrong"}
            if self.key not in (None, data["identity"]) and not data["replace"]:
                return 409, {"error": "already registered"}
            self.key = data["identity"]
            return 201, {"device_id": NODE}
        if self.key is None:
            return 404, {"error": "device is not registered"}
        if path == "/challenge":
            return 200, {"nonce": NONCE}
        if path == "/reference-values/from-device":
            self.firmware = True
            return 201, {"device_id": NODE}
        result = "warning" if self.firmware else "untrusted"
        return 200, {"device_id": NODE, "result": result, "reasons": []}


@pytest.fixture
def fake(aioclient_mock):
    return FakeVerifier(aioclient_mock)


@pytest.fixture
async def empty(hass, device):
    """A verifier without devices, already running."""
    entry = MockConfigEntry(domain=DOMAIN, version=2, title=URL, options={CONF_URL: URL, CONF_INTERVAL: 15})
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    return entry


def status(hass):
    return next(s.state for s in hass.states.async_all("sensor") if "reason_codes" in s.attributes)


def authorized(mock):
    """Paths of the calls that carried the admin token."""
    return [call[1].path for call in mock.mock_calls if ADMIN in str(call[3])]


async def subentry_flow(hass, entry, user_input, **context):
    flows = hass.config_entries.subentries
    flow = await flows.async_init((entry.entry_id, "device"), context=context or {"source": "user"})
    if user_input is None:
        return flow
    result = await flows.async_configure(flow["flow_id"], user_input)
    await hass.async_block_till_done()
    return result


async def submit(hass, flow, **data):
    result = await hass.config_entries.subentries.async_configure(flow["flow_id"], data)
    await hass.async_block_till_done()
    return result


async def test_discovery_enrolls_with_first_verifier(hass, device, node, fake, aioclient_mock, caplog):
    esphome_mac(hass, device)
    flow = await confirm(hass, await discover(hass), **FIRST)
    assert (flow["type"], flow["step_id"], flow["errors"]) == (FlowResultType.FORM, "enroll", {})
    assert flow["description_placeholders"]["name"] == NODE
    assert not hass.config_entries.async_entries(DOMAIN)
    result = await confirm(hass, flow, **{CONF_ADMIN_TOKEN: f" {ADMIN}\n"})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert devices(result["result"]) == [(NODE, {CONF_DEVICE_ID: device.id, CONF_NODE: NODE}, device.id)]
    assert status(hass) == "warning"
    assert authorized(aioclient_mock) == ["/devices/from-identity", "/reference-values/from-device"]
    sent = dict(fake.requests)
    assert ("/devices/from-identity", {"device_id": NODE, "identity": "aWQ=", "replace": False}) in fake.requests
    assert sent["/reference-values/from-device"] == {
        "device_id": NODE, "token": "dG9rZW4=", "version": "", "interval_max": 60,
    }  # fmt: skip
    # The admin token is neither stored nor logged
    assert ADMIN not in str(result["result"].as_dict()) and ADMIN not in caplog.text


async def test_discovery_enrolls_with_known_verifier(hass, empty, device, node, fake):
    esphome_mac(hass, device)
    flow = await confirm(hass, await discover(hass))
    assert (flow["step_id"], len(empty.subentries)) == ("enroll", 0)
    assert reason(await confirm(hass, flow, **TOKEN)) == "device_added"
    assert len(empty.subentries) == 1 and status(hass) == "warning"


async def test_add_by_hand_enrolls(hass, empty, device, node, fake):
    flow = await subentry_flow(hass, empty, {CONF_DEVICE_ID: device.id})
    assert (flow["step_id"], flow["errors"]) == ("enroll", {})
    assert (await submit(hass, flow, **TOKEN))["type"] is FlowResultType.CREATE_ENTRY
    assert len(empty.subentries) == 1 and status(hass) == "warning"


@pytest.mark.parametrize(
    "path, code, errors",
    [
        ("/devices/from-identity", 401, {CONF_ADMIN_TOKEN: "wrong_token"}),
        ("/devices/from-identity", 409, {"base": "already_registered"}),
        ("/devices/from-identity", 400, {"base": "refused"}),
        ("/devices/from-identity", 500, {"base": "cannot_connect"}),
        ("/devices/from-identity", 307, {"base": "cannot_connect"}),
        ("/reference-values/from-device", 422, {"base": "refused"}),
    ],
)
async def test_errors_can_be_repeated(hass, empty, device, node, fake, path, code, errors):
    flow = await subentry_flow(hass, empty, {CONF_DEVICE_ID: device.id})
    fake.failures[path] = code
    flow = await submit(hass, flow, **TOKEN)
    assert flow["errors"] == errors and not empty.subentries
    assert (flow["description_placeholders"]["reason"] == "the reason") == (errors == {"base": "refused"})
    assert ADMIN not in str(flow["data_schema"].schema)  # not filled in again
    fake.failures.clear()
    assert (await submit(hass, flow, **TOKEN))["type"] is FlowResultType.CREATE_ENTRY


async def test_device_reports_error(hass, empty, device, node, fake):
    flow = await subentry_flow(hass, empty, {CONF_DEVICE_ID: device.id})
    node.identity = {"device_id": device.id, "error": "busy"}
    flow = await submit(hass, flow, **TOKEN)
    assert flow["errors"] == {"base": "no_response"} and "busy" in flow["description_placeholders"]["reason"]
    assert fake.key is None and not empty.subentries


async def test_old_verifier_refers_to_the_dashboard(hass, empty, device, node, aioclient_mock):
    aioclient_mock.post(f"{URL}/challenge", status=404, json={"error": "device is not registered"})
    aioclient_mock.post(f"{URL}/devices/from-identity", status=404, text="404 page not found")
    flow = await subentry_flow(hass, empty, {CONF_DEVICE_ID: device.id})
    assert (flow["step_id"], flow["errors"]) == ("user", {"base": "not_registered"})


async def test_verifier_removed_while_enrolling(hass, empty, device, node, fake):
    esphome_mac(hass, device)
    flow = await confirm(hass, await discover(hass))
    await hass.config_entries.async_remove(empty.entry_id)
    flow = await confirm(hass, flow, **TOKEN)
    assert flow["step_id"] == "discovery_verifier"
    assert (await confirm(hass, flow, **FIRST))["type"] is FlowResultType.CREATE_ENTRY


async def test_added_by_hand_while_enrolling(hass, empty, device, node, fake):
    esphome_mac(hass, device)
    flow = await confirm(hass, await discover(hass))
    await submit(hass, await subentry_flow(hass, empty, {CONF_DEVICE_ID: device.id}), **TOKEN)
    assert reason(await confirm(hass, flow, **TOKEN)) == "already_configured"
    assert len(empty.subentries) == 1


async def again(hass, entry):
    (subentry_id,) = entry.subentries
    return await subentry_flow(hass, entry, None, source="reconfigure", subentry_id=subentry_id)


async def test_enroll_again_after_update(hass, entry, node, fake):
    fake.key = "aWQ="
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert status(hass) == "untrusted"
    flow = await again(hass, entry)
    assert (flow["step_id"], list(flow["data_schema"].schema)) == ("reconfigure", [CONF_ADMIN_TOKEN])
    assert reason(await submit(hass, flow, **TOKEN)) == "reconfigure_successful"
    assert status(hass) == "warning"  # checked again right away


async def test_new_key_only_after_confirmation(hass, entry, node, fake):
    fake.key = "old key"
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    flow = await submit(hass, await again(hass, entry), **TOKEN)
    assert flow["errors"] == {"base": "key_changed"} and CONF_REPLACE in flow["data_schema"].schema
    flow = await submit(hass, flow, **TOKEN, **{CONF_REPLACE: False})
    assert (flow["errors"], fake.key, fake.firmware) == ({"base": "key_changed"}, "old key", False)
    assert reason(await submit(hass, flow, **TOKEN, **{CONF_REPLACE: True})) == "reconfigure_successful"
    assert (fake.key, status(hass)) == ("aWQ=", "warning")


@pytest.mark.parametrize(
    "answer, abort", [({"status": 404}, "verifier_too_old"), ({"exc": TimeoutError()}, "cannot_connect")]
)
async def test_enroll_again_needs_a_new_verifier(hass, entry, aioclient_mock, answer, abort):
    aioclient_mock.post(f"{URL}/devices/from-identity", **answer)
    assert reason(await again(hass, entry)) == abort
