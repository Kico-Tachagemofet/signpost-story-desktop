"""Versioned isolated combat execution; the host remains the save authority."""

RUNTIME_VERSION = "1.1.0"
BP_A_PIN = "sha256:7687cc1cec85c19b337dec38af10e027263008a7723825fcb9e30d958906ddfa"
BP_B_SOURCE_PIN = "sha256:1f881129551a083097c1010818f326d9e0ffd18e37ca0428a6c4b5a7cf9a446b"
BP_B_CONTENT_PIN = "sha256:76191d8c604a7139bf6e4e0e33c3818938c1d4d14d6c236afc014886f55e571b"
BQ_SOURCE_PIN = "sha256:107f20a409a9ac04c7f6d70d4da88180d398800880573f0869fcaa47e7bab6f1"
TRANSACTION_POLICY_VERSION = "runtime.transaction.1.0.0"

# An explicit process-wide pure-validator compatibility policy. Physical loader
# checks remain uncached. Initialize before any runtime consumer imports BQ.
from .installation_cache import install as _install_pure_validation_cache
_install_pure_validation_cache()
