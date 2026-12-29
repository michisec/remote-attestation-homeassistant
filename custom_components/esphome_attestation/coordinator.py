"""Mediates between verifier and device. Judges nothing itself."""

import asyncio
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from enum import StrEnum
import logging
from typing import Any

from homeassistant.config_entries import ConfigEntry, ConfigSubentry
from homeassistant.const import ATTR_DEVICE_ID, CONF_DEVICE_ID, CONF_URL
from homeassistant.core import Event, HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator
from homeassistant.util import dt as dt_util

from .const import ACTION_ATTEST, ANSWER_TIMEOUT, CONF_INTERVAL, CONF_NODE, DEFAULT_INTERVAL, DOMAIN, EVENT_TOKEN
from .verifier import NotRegisteredError, VerifierClient, VerifierError

_LOGGER = logging.getLogger(__name__)

# Subentry ID -> device
type AttestationConfigEntry = ConfigEntry[dict[str, AttestationCoordinator]]


class Status(StrEnum):
    TRUSTED = "trusted"
    WARNING = "warning"
    UNTRUSTED = "untrusted"
    # No result from the verifier. Never counts as trusted.
    NO_RESPONSE = "no_response"
    VERIFIER_ERROR = "verifier_error"
    NOT_REGISTERED = "not_registered"


@dataclass(frozen=True)
class CheckResult:
    status: Status
    reasons: list[str] = field(default_factory=list)
    codes: list[str] = field(default_factory=list)
    verified_at: datetime | None = None  # time of the last completed check
    version: str | None = None


class DeviceError(Exception):
    """The device did not answer or answered with an error."""


def action_name(node: str) -> str:
    """Name of the action as registered by the ESPHome integration."""
    return f"{node.replace('-', '_')}_{ACTION_ATTEST}"


class AttestationCoordinator(DataUpdateCoordinator[CheckResult]):
    config_entry: AttestationConfigEntry

    def __init__(self, hass: HomeAssistant, entry: AttestationConfigEntry, subentry: ConfigSubentry) -> None:
        super().__init__(
            hass,
            _LOGGER,
            config_entry=entry,
            name=f"{DOMAIN} {subentry.data[CONF_NODE]}",
            update_interval=timedelta(minutes=entry.options.get(CONF_INTERVAL, DEFAULT_INTERVAL)),
        )
        self.subentry_id = subentry.subentry_id
        self.node: str = subentry.data[CONF_NODE]
        self.device_id: str = subentry.data[CONF_DEVICE_ID]
        self._checking = asyncio.Lock()  # the device handles only one request at a time
        self._verifier = VerifierClient(async_get_clientsession(hass), entry.options[CONF_URL])

    async def async_first_check(self, _: HomeAssistant) -> None:
        await self.async_refresh()

    async def _async_update_data(self) -> CheckResult:
        """Errors become the status, an old 'trusted' never stays."""
        async with self._checking:
            return await self._check()

    async def _check(self) -> CheckResult:
        try:
            nonce = await self._verifier.challenge(self.node)
            token = await self._ask_device(nonce)
            return self._from_verdict(await self._verifier.verify(self.node, token))
        except NotRegisteredError as err:
            return self._failure(Status.NOT_REGISTERED, err)
        except VerifierError as err:
            return self._failure(Status.VERIFIER_ERROR, err)
        except DeviceError as err:
            return self._failure(Status.NO_RESPONSE, err)

    async def _ask_device(self, nonce: str) -> str:
        """Sends the nonce to the device and waits for the event with the token."""
        if dr.async_get(self.hass).async_get(self.device_id) is None:
            raise DeviceError("The ESPHome device was removed from Home Assistant. Delete it here and add it again")
        answer: asyncio.Future[dict[str, Any]] = self.hass.loop.create_future()

        @callback
        def on_event(event: Event) -> None:
            data = event.data
            if data.get(ATTR_DEVICE_ID) == self.device_id and data.get("nonce") == nonce and not answer.done():
                answer.set_result(data)

        unsubscribe = self.hass.bus.async_listen(EVENT_TOKEN, on_event)
        try:
            async with asyncio.timeout(ANSWER_TIMEOUT.total_seconds()):
                await self.hass.services.async_call("esphome", action_name(self.node), {"nonce": nonce}, blocking=True)
                data = await answer
        except TimeoutError as err:
            raise DeviceError("The device did not answer in time") from err
        except HomeAssistantError as err:  # also: action is missing or device not connected
            raise DeviceError(f"The device cannot be reached: {err}") from err
        finally:
            unsubscribe()
        if token := data.get("token"):
            return token
        raise DeviceError(f"The device reports an error: {data.get('error', 'no token')}")

    def _from_verdict(self, verdict: dict[str, Any]) -> CheckResult:
        """Takes over the verdict. Anything unknown counts as a verifier error."""
        result = verdict.get("result")
        if verdict.get("device_id") != self.node or result not in (Status.TRUSTED, Status.WARNING, Status.UNTRUSTED):
            raise VerifierError("Unexpected response")
        reasons = verdict.get("reasons") or []
        return CheckResult(
            status=Status(result),
            reasons=[str(r.get("text", "")) for r in reasons],
            codes=[str(r.get("code", "")) for r in reasons],
            verified_at=dt_util.parse_datetime(str(verdict.get("verified_at"))) or dt_util.utcnow(),
            version=verdict.get("version"),
        )

    def _failure(self, status: Status, err: Exception) -> CheckResult:
        _LOGGER.warning("Check of %s not completed: %s", self.node, err)
        previous = self.data.verified_at if self.data else None
        return CheckResult(status=status, reasons=[str(err)], codes=[status.value], verified_at=previous)
