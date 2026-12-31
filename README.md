<div align="center">

<img src="custom_components/esphome_attestation/brand/icon.png" alt="" width="80">

# Remote Attestation for ESPHome: Home Assistant integration

**See in Home Assistant whether your ESPHome devices run the firmware you approved.**

[![Release](https://img.shields.io/github/v/release/michisec/remote-attestation-homeassistant?include_prereleases&label=release)](https://github.com/michisec/remote-attestation-homeassistant/releases)
[![Test](https://img.shields.io/github/actions/workflow/status/michisec/remote-attestation-homeassistant/test.yml?branch=main&label=test)](https://github.com/michisec/remote-attestation-homeassistant/actions/workflows/test.yml)
[![Home Assistant](https://img.shields.io/badge/Home%20Assistant-2026.10%2B-18BCF2?logo=homeassistant&logoColor=white)](#installation)
[![License](https://img.shields.io/github/license/michisec/remote-attestation-homeassistant)](LICENSE)

</div>

Your devices sign a report about the software they are running. The [verifier](https://github.com/michisec/remote-attestation-verifier), a small server in your home network, compares it with the firmware you approved. This integration fetches the report, has it checked and shows the outcome on the existing ESPHome device.

## Features

- **Automatic checks:** every 15 minutes, or at the interval you set
- **Discovery:** finds devices with `attestation:` by itself
- **Enrolling:** registers new devices with the verifier
- **Automations:** use the result like any other entity

## Installation

You need **Home Assistant 2026.10** or later, a running [verifier](https://github.com/michisec/remote-attestation-dashboard#get-started) and a device prepared with [Remote Attestation for ESPHome](https://github.com/michisec/remote-attestation-for-esphome).

[![Open in HACS](https://my.home-assistant.io/badges/hacs_repository.svg)](https://my.home-assistant.io/redirect/hacs_repository/?owner=michisec&repository=remote-attestation-homeassistant&category=integration)

1. Add the device to the ESPHome integration as usual.
2. Open this repository in HACS with the button and download it. Without HACS, copy `custom_components/esphome_attestation` into the `custom_components` folder of your configuration.
3. Restart Home Assistant. It then discovers the device under **Settings → Devices & services**.
4. Enter the address of the verifier, for example `http://ADDRESS:8080`. This is only needed for the first device.
5. If the verifier does not know the device yet, enter its admin token to enroll the device.

If the device is not discovered, add the integration **Remote Attestation for ESPHome** there and then choose **Add device**.

> [!IMPORTANT]
> Only enroll a device you have just flashed yourself. The firmware it runs at that moment is accepted as it is, only later changes are noticed. For a stricter check, add the device with its firmware file in the [dashboard](https://github.com/michisec/remote-attestation-dashboard).
>
> Only use it in your home network. With an `http://` address, the admin token is sent without encryption.

## Entities

| Entity | Content |
|---|---|
| **Trusted** | "Yes" only if everything is valid and the device is hardened, "No" for every other result and every error |
| **Attestation** | Result of the check, with the reason and the firmware version as attributes |
| **Last check** | Time of the last result from the verifier |
| **Check now** | Starts a check immediately |

**Valid, with limitations** is the best result at the moment, so **Trusted** still shows "No". [What the result means](https://github.com/michisec/remote-attestation-for-esphome#what-the-result-means) explains why.

## More

- **Settings:** [Configuration](docs/configuration.md) covers the check interval, discovery, enrolling again and the values of the entities
- **Development:** [docs/development.md](docs/development.md)

## License

[Apache License 2.0](LICENSE). This is an independent community project, not affiliated with or endorsed by ESPHome, Home Assistant or the Open Home Foundation.
