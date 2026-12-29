# Remote Attestation for ESPHome: Home Assistant integration

Shows in Home Assistant whether your ESPHome devices run the expected firmware. It is one part of [Remote Attestation for ESPHome](https://github.com/michisec/remote-attestation-for-esphome). **Start there**: the integration needs a device with the `attestation:` component and a running [verifier](https://github.com/michisec/remote-attestation-verifier).

This is an independent community project, not affiliated with or endorsed by ESPHome or the Open Home Foundation.

## Installation

Needs **Home Assistant 2026.10** or later.

1. Add the device to the ESPHome integration as usual.
2. In HACS, add `https://github.com/michisec/remote-attestation-homeassistant` under **Custom repositories** as an **Integration** and install **Remote Attestation for ESPHome**. Without HACS, copy `custom_components/esphome_attestation` into the `custom_components` folder of your configuration.
3. Restart Home Assistant. It then discovers the device under **Settings → Devices & services**.
4. Enter the address of the verifier, for example `http://ADDRESS:8080`. This is only needed for the first device.

If the device is not discovered, add the integration **Remote Attestation for ESPHome** there and then choose **Add device**.

## Discovery and settings

Devices with `attestation:` also announce themselves via mDNS (TXT record `attestation=1` on `_esphomelib._tcp`). Home Assistant then offers them under Devices & services. This needs `mdns:` to be enabled (the default) and mDNS to reach Home Assistant. With Thread, the device sends the record to the border router, which announces it in the home network. The record is only a hint: the verdict still comes from the verifier. Devices with older firmware need an update first, or are added by hand.

The verifier is one entry in the integration, its devices are listed below it. Address and check interval are set once and apply to all of them, change them with **Configure**. The first device asks for the address, later ones only for a confirmation. For another verifier, add the integration again.

Versions from before this repository was public had one entry per device. Entries with the same address are merged at the first start. Entities keep their names and history, and the shortest check interval applies. Going back to an old version afterwards needs a backup of Home Assistant.

## Entities

The entities appear directly on the existing ESPHome device:

| Entity | Content |
|---|---|
| Trusted | "Yes" only for `trusted`, "No" for every other result and every error |
| Attestation | result of the verifier, or `no_response`, `verifier_error`, `not_registered`. Attributes: `reason`, `reason_codes`, `firmware_version` |
| Last check | last result of the verifier, stays as it is during outages |
| Check now | starts a check immediately |

After a restart the values are unknown until the first check. A Markdown card, for example, shows the reason, adjust the name of the entity:

```yaml
type: markdown
content: "{{ state_attr('sensor.my_device_attestation', 'reason') }}"
```

## Development

The tests need Python 3.14:

```bash
pip install -r requirements-ha.txt
```

```bash
pytest -c tests_ha/pytest.ini tests_ha
```

`tests_ha/e2e.py` runs a real Home Assistant with a virtual device. It is called by the end-to-end tests in [remote-attestation-for-esphome](https://github.com/michisec/remote-attestation-for-esphome/blob/main/docs/development.md#tests).

To release, raise `version` in `manifest.json`, merge, then publish a GitHub release.

## License

[Apache License 2.0](LICENSE)
