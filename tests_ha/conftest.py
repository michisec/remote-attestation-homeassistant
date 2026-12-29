from homeassistant.const import CONF_DEVICE_ID, CONF_URL
from homeassistant.core import HomeAssistant, ServiceCall
from homeassistant.helpers import device_registry as dr
from homeassistant.setup import async_setup_component
import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry, MockModule, mock_integration

from custom_components.esphome_attestation.const import CONF_INTERVAL, CONF_NODE, DOMAIN

URL = "http://verifier:8080"
NONCE = "ab" * 32
NODE = "wohn-zimmer"


@pytest.fixture(autouse=True)
def _custom(enable_custom_integrations):
    return


@pytest.fixture
async def device(hass: HomeAssistant):
    """ESPHome device in the registry. The end-to-end test checks the real ESPHome integration."""
    mock_integration(hass, MockModule("esphome"))
    assert await async_setup_component(hass, "esphome", {})
    entry = MockConfigEntry(domain="esphome", data={"device_name": NODE})
    entry.add_to_hass(hass)
    return dr.async_get(hass).async_get_or_create(
        config_entry_id=entry.entry_id, connections={(dr.CONNECTION_NETWORK_MAC, "aa:bb:cc:dd:ee:ff")}, name=NODE
    )


class Node:
    """Answers the actions, normally like the real device."""

    def __init__(self, hass, device_id):
        self.hass, self.device_id, self.calls = hass, device_id, 0
        self.answers = lambda nonce: [{"device_id": device_id, "nonce": nonce, "token": "dG9rZW4="}]
        self.identity = {"device_id": device_id, "identity": "aWQ=", "interval_max": "60"}

    async def send_identity(self, call: ServiceCall):
        self.hass.bus.async_fire("esphome.attestation_identity", self.identity)

    async def attest(self, call: ServiceCall):
        self.calls += 1
        for answer in self.answers(call.data["nonce"]):
            self.hass.bus.async_fire("esphome.attestation_token", answer)


@pytest.fixture
def node(hass, device):
    node = Node(hass, device.id)
    hass.services.async_register("esphome", "wohn_zimmer_attest", node.attest)
    hass.services.async_register("esphome", "wohn_zimmer_attestation_identity", node.send_identity)
    return node


def subentry(device, node=NODE):
    data = {CONF_DEVICE_ID: device.id, CONF_NODE: node}
    return {"data": data, "subentry_type": "device", "title": node, "unique_id": device.id}


@pytest.fixture
def entry(hass, device):
    entry = MockConfigEntry(
        domain=DOMAIN,
        version=2,
        title=URL,
        options={CONF_URL: URL, CONF_INTERVAL: 15},
        subentries_data=[subentry(device)],
    )
    entry.add_to_hass(hass)
    return entry


@pytest.fixture
def verifier(aioclient_mock):
    """Sets what /verify answers."""

    def answer(result="trusted", reasons=(), **extra):
        aioclient_mock.clear_requests()
        aioclient_mock.get(f"{URL}/healthz", status=204)
        aioclient_mock.post(f"{URL}/challenge", json={"nonce": NONCE, "expires_in": 60})
        body = {"device_id": NODE, "result": result, "reasons": list(reasons), "version": "1.2",
                "verified_at": "2026-12-27T12:00:00Z"}  # fmt: skip
        aioclient_mock.post(f"{URL}/verify", json=body | extra)
        return aioclient_mock

    answer()
    return answer
