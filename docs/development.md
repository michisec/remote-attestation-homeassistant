# Development

Pinned: Python 3.14, Home Assistant 2026.10 for the tests. That is the oldest supported version, also in [hacs.json](../hacs.json). To raise it, change `hacs.json`, [requirements-ha.txt](../requirements-ha.txt) and the README together.

## Where to find what

| Folder | Content |
|---|---|
| `custom_components/esphome_attestation` | the integration |
| `tests_ha` | tests with a mocked verifier. `e2e.py` is called by the end-to-end tests in [remote-attestation-for-esphome](https://github.com/michisec/remote-attestation-for-esphome/blob/main/docs/development.md#tests) |

In the integration:

| File | Task |
|---|---|
| `config_flow.py` | setup, discovery, enrolling and options |
| `coordinator.py` | gets the token from the device and the result from the verifier |
| `verifier.py` | client for the HTTP API of the [verifier](https://github.com/michisec/remote-attestation-verifier) |
| `entity.py`, `sensor.py`, `binary_sensor.py`, `button.py` | entities |
| `const.py` | names of actions and events, they must match the ESPHome component |
| `translations` | texts in German and English |

## Tests

They need Python 3.14 and Linux, for example WSL. Use an own environment:

```bash
pip install -r requirements-ha.txt
```

```bash
ruff check && ruff format --check && pytest -c tests_ha/pytest.ini tests_ha
```

GitHub Actions also runs [hassfest](https://developers.home-assistant.io/docs/creating_integration_manifest/) and the validation of [HACS](https://hacs.xyz/docs/publish/action). To run hassfest here:

```bash
docker run --rm -v "$PWD:/github/workspace" ghcr.io/home-assistant/hassfest
```

`tests_ha/e2e.py` runs a real Home Assistant with a virtual device and does not run in GitHub Actions.

## Releases

On GitHub, open **Actions → Create Release → Run workflow** on `main` and enter the version, for example `1.2.3`, or `1.2.3-rc.1` for a pre-release. The workflow

1. runs all tests,
2. sets the version in [manifest.json](../custom_components/esphome_attestation/manifest.json) and commits it to `main`,
3. drafts the GitHub release.

Check the draft and publish it. Only then GitHub creates the tag `v1.2.3`, and HACS shows the update. HACS offers pre-releases only to users who turned them on. Until there is a stable release, everyone else gets the current `main`.
