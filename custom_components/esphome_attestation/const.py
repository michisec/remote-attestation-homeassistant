"""Constants of the integration."""

from datetime import timedelta

DOMAIN = "esphome_attestation"

CONF_NODE = "node"  # name of the ESPHome device, also its device_id at the verifier
CONF_INTERVAL = "interval_minutes"
CONF_VERIFIER = "verifier"  # ID of an entry, only in the dialog for a discovered device

SUBENTRY_DEVICE = "device"

DEFAULT_INTERVAL = 15
ANSWER_TIMEOUT = timedelta(seconds=30)
VERIFIER_TIMEOUT = timedelta(seconds=15)

ACTION_ATTEST = "attest"
EVENT_TOKEN = "esphome.attestation_token"
