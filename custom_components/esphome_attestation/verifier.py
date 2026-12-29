"""Client for the REST API of the verifier."""

from typing import Any

from aiohttp import ClientError, ClientSession, ClientTimeout

from .const import VERIFIER_TIMEOUT

_TIMEOUT = ClientTimeout(total=VERIFIER_TIMEOUT.total_seconds())


class VerifierError(Exception):
    """The verifier cannot be reached or does not give a usable answer."""


class NotRegisteredError(VerifierError):
    """The device is not registered with the verifier."""


class WrongTokenError(VerifierError):
    """The admin token is missing or wrong."""


class AlreadyRegisteredError(VerifierError):
    """The name or the key belongs to another device."""


class RefusedError(VerifierError):
    """The verifier does not accept what the device sent. The text says why."""


_REFUSED = {400: RefusedError, 401: WrongTokenError, 409: AlreadyRegisteredError, 422: RefusedError}


def normalize_url(url: str) -> str:
    """The same verifier must not get two entries because of a slash at the end."""
    return url.strip().rstrip("/")


class VerifierClient:
    def __init__(self, session: ClientSession, url: str) -> None:
        self._session = session
        self._url = normalize_url(url)

    async def ping(self) -> None:
        """Raises an error unless a verifier runs at this address."""
        try:
            async with self._session.get(self._url + "/healthz", timeout=_TIMEOUT) as response:
                if response.status != 204:
                    raise VerifierError(f"HTTP {response.status}")
        except (TimeoutError, ClientError, ValueError) as err:
            raise VerifierError(str(err) or type(err).__name__) from err

    async def challenge(self, device_id: str) -> str:
        """Fetches a new nonce in hex."""
        answer = await self._post("/challenge", {"device_id": device_id})
        nonce = answer.get("nonce")
        if not isinstance(nonce, str) or len(nonce) != 64:
            raise VerifierError("Response without a valid nonce")
        return nonce

    async def verify(self, device_id: str, token: str) -> dict[str, Any]:
        return await self._post("/verify", {"device_id": device_id, "token": token})

    async def can_enroll(self) -> bool:
        """Older verifiers do not have the call used by enroll. A request without a token changes nothing."""
        try:
            async with self._session.post(self._url + "/devices/from-identity", json={}, timeout=_TIMEOUT) as response:
                return response.status == 401
        except (TimeoutError, ClientError, ValueError) as err:
            raise VerifierError(str(err) or type(err).__name__) from err

    async def enroll(self, admin_token: str, device_id: str, identity: str, replace: bool) -> None:
        """Registers the device. If it is already registered with this key, nothing changes."""
        body = {"device_id": device_id, "identity": identity, "replace": replace}
        await self._post("/devices/from-identity", body, admin_token)

    async def allow_firmware(
        self, admin_token: str, device_id: str, token: str, version: str, interval_max: int
    ) -> None:
        """Allows the firmware that the device runs right now."""
        body = {"device_id": device_id, "token": token, "version": version, "interval_max": interval_max}
        await self._post("/reference-values/from-device", body, admin_token)

    async def _post(self, path: str, body: dict[str, Any], admin_token: str | None = None) -> dict[str, Any]:
        headers = {"Authorization": f"Bearer {admin_token}"} if admin_token else None
        try:
            # The token must not go to the target of a redirect.
            async with self._session.post(
                self._url + path, json=body, headers=headers, timeout=_TIMEOUT, allow_redirects=admin_token is None
            ) as response:
                answer = await response.json()
        except (TimeoutError, ClientError, ValueError) as err:
            raise VerifierError(str(err) or type(err).__name__) from err
        if not isinstance(answer, dict):
            raise VerifierError("Unexpected response")
        if response.status == 404 and "error" in answer:
            raise NotRegisteredError(str(answer["error"]))
        if response.status not in (200, 201):
            error = _REFUSED.get(response.status, VerifierError)
            raise error(str(answer.get("error", f"HTTP {response.status}")))
        return answer
