"""Client for the REST API of the verifier."""

import asyncio
from typing import Any

from aiohttp import ClientError, ClientSession, ClientTimeout

from .const import VERIFIER_TIMEOUT

_TIMEOUT = ClientTimeout(total=VERIFIER_TIMEOUT.total_seconds())


class VerifierError(Exception):
    """The verifier cannot be reached or does not give a usable answer."""


class NotRegisteredError(VerifierError):
    """The device is not registered with the verifier."""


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
        except (ClientError, asyncio.TimeoutError, ValueError) as err:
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

    async def _post(self, path: str, body: dict[str, str]) -> dict[str, Any]:
        try:
            async with self._session.post(self._url + path, json=body, timeout=_TIMEOUT) as response:
                answer = await response.json()
        except (ClientError, asyncio.TimeoutError, ValueError) as err:
            raise VerifierError(str(err) or type(err).__name__) from err
        if not isinstance(answer, dict):
            raise VerifierError("Unexpected response")
        if response.status == 404 and "error" in answer:
            raise NotRegisteredError(str(answer["error"]))
        if response.status != 200:
            raise VerifierError(str(answer.get("error", f"HTTP {response.status}")))
        return answer
