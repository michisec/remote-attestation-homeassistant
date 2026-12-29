"""Starts a real Home Assistant and runs through the whole sequence.

Called by tests/test_home_assistant.py in remote-attestation-for-esphome, in a Python environment with homeassistant.
Arguments: <config folder> <verifier URL> <ESPHome port> <app image> <PID of the virtual device> <API key>
Prints the state after each step as JSON at the end.
"""

import asyncio
import json
import logging
import os
from pathlib import Path
import signal
import socket
import sys

from homeassistant import bootstrap, runner
from homeassistant.helpers import device_registry as dr, entity_registry as er

DOMAIN = "esphome_attestation"


async def wait_for(condition, seconds=60):
    for _ in range(seconds * 10):
        if (value := condition()) is not None:
            return value
        await asyncio.sleep(0.1)
    raise TimeoutError


async def main(config: Path, verifier: str, port: int, app: Path, pid: int, key: str) -> dict:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        http_port = s.getsockname()[1]
    (config / "configuration.yaml").write_text(f"http:\n  server_host: 127.0.0.1\n  server_port: {http_port}\n")
    (config / "custom_components").symlink_to(Path(__file__).parent.parent / "custom_components")
    hass = await bootstrap.async_setup_hass(
        runner.RuntimeConfig(config_dir=str(config), skip_pip=False, log_rotate_days=None)
    )
    assert hass is not None and not hass.config.recovery_mode
    await hass.async_start()
    out = {}
    try:
        flow = hass.config_entries.flow
        result = await flow.async_init("esphome", context={"source": "user"}, data={"host": "127.0.0.1", "port": port})
        assert (result["type"], result["step_id"]) == ("form", "encryption_key"), result
        result = await flow.async_configure(result["flow_id"], {"noise_psk": key})
        assert result["type"] == "create_entry", result
        await wait_for(lambda: hass.services.has_service("esphome", "virtual_device_attest") or None)
        esphome = result["result"]
        device = dr.async_entries_for_config_entry(dr.async_get(hass), esphome.entry_id)[0]

        data = {"url": verifier, "interval_minutes": 15}
        result = await flow.async_init(DOMAIN, context={"source": "user"}, data=data)
        assert result["type"] == "create_entry", result
        result = await hass.config_entries.subentries.async_init(
            (result["result"].entry_id, "device"), context={"source": "user"}, data={"device_id": device.id}
        )
        assert result["type"] == "create_entry", result
        await hass.async_block_till_done()
        ids = {e.unique_id.split("_", 1)[1]: e for e in er.async_get(hass).entities.values() if e.platform == DOMAIN}
        out["same_device"] = {e.device_id for e in ids.values()} == {device.id}

        def snapshot():
            status = hass.states.get(ids["status"].entity_id)
            return {
                "trusted": hass.states.get(ids["trusted"].entity_id).state,
                "status": status.state,
                "codes": status.attributes.get("reason_codes"),
                "last_check": hass.states.get(ids["last_check"].entity_id).state,
            }

        async def press():
            await hass.services.async_call("button", "press", {"entity_id": ids["check_now"].entity_id}, blocking=True)
            return snapshot()

        await wait_for(lambda: None if snapshot()["status"] == "unknown" else True)
        out["first"] = snapshot()
        out["again"] = await press()

        content = bytearray(app.read_bytes())
        content[50_000] ^= 1
        app.write_bytes(content)
        out["tampered"] = await press()

        os.kill(pid, signal.SIGKILL)
        await asyncio.sleep(1)
        out["offline"] = await press()
    finally:
        await hass.async_stop(force=True)
    return out


if __name__ == "__main__":
    logging.basicConfig(level=logging.WARNING, stream=sys.stderr)
    args = sys.argv[1:]
    print(
        "RESULT "
        + json.dumps(asyncio.run(main(Path(args[0]), args[1], int(args[2]), Path(args[3]), int(args[4]), args[5])))
    )
    sys.stdout.flush()
    os._exit(0)  # HA leaves background threads behind
