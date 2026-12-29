# AGENTS.md

Guide for coding agents and new contributors. This integration shows in Home Assistant whether ESPHome devices run the expected firmware. It is one of four parts, see [Remote Attestation for ESPHome](https://github.com/michisec/remote-attestation-for-esphome).

| Folder | Content |
|---|---|
| `custom_components/esphome_attestation` | the integration |
| `tests_ha` | tests with a mocked verifier. `e2e.py` is called by the end-to-end tests in remote-attestation-for-esphome |

It uses the HTTP API of the [verifier](https://github.com/michisec/remote-attestation-verifier) and the actions and events of the ESPHome component. Their names are in `const.py` and must match the other repositories.

## Checking a change

Run `pytest -c tests_ha/pytest.ini tests_ha` (Python 3.14, own environment with `requirements-ha.txt`).

- There is no CI. Nobody else notices a broken test.
- Say which tests did not run.

## Rules

- **Fail closed.** Anything unknown, missing or broken must never count as trusted.
- Texts are in `translations`, always change German and English together.

## Style

- Code, comments, documentation and commit messages are in English and in short, plain sentences. Comments explain why, not what.
- Texts for users name the next step, for example "First run: attctl setup".
- Avoid new dependencies and abstractions with only one use.
- Commit messages follow [Conventional Commits](https://www.conventionalcommits.org/en/v1.0.0/), for example `fix(config-flow): accept an address with a path`. Types: `feat`, `fix`, `docs`, `test`, `refactor`, `build`, `chore`. The scope is optional and names the part, for example `config-flow`. A change that breaks existing entries, entities or automations gets a `!` and a `BREAKING CHANGE:` footer.
- The title is short and imperative, the body says why and how it was tested. One topic per commit.
