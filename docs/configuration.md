# Configuration

You need none of this to get started, see the [README](../README.md).

## Verifier and check interval

The verifier is one entry in the integration, its devices are listed below it. Address and check interval are set once and apply to all of them, change them with **Configure**. The first device asks for the address, later ones only for a confirmation. For another verifier, add the integration again.

Versions from before this repository was public had one entry per device. Entries with the same address are merged at the first start. Entities keep their names and history, and the shortest check interval applies. Going back to an old version afterwards needs a backup of Home Assistant.

## Discovery

Devices with `attestation:` also announce themselves via mDNS (TXT record `attestation=1` on `_esphomelib._tcp`). Home Assistant then offers them under Devices & services. This needs `mdns:` to be enabled (the default) and mDNS to reach Home Assistant. With Thread, the device sends the record to the border router, which announces it in the home network. The record is only a hint: the verdict still comes from the verifier. Devices with older firmware need an update first, or are added by hand.

## Enrolling again

A device becomes untrusted after its flash was erased, or after an update whose firmware file was not added in the dashboard. If you did that yourself, open the integration and click the gear next to the device (**Enroll again**). A new key is only accepted after you confirm it.

The admin token is asked for every time and never stored. It is sent to the verifier, without encryption if its address starts with `http://`. This needs a verifier that supports it, with an older one the dialog refers to the dashboard.

## Values of the entities

**Attestation** has the result of the verifier (`trusted`, `warning`, `untrusted`) or, without one, `no_response`, `verifier_error` or `not_registered`. Its attributes are `reason`, `reason_codes` and `firmware_version`. **Last check** stays as it is during outages. After a restart the values are unknown until the first check.

A Markdown card, for example, shows why a device is not trusted. Adjust the name of the entity:

```yaml
type: markdown
content: "{{ state_attr('sensor.my_device_attestation', 'reason') }}"
```
