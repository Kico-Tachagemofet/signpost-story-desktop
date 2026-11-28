"""Versioned, isolated combat DTO contracts. No engine, host, I/O, or model imports.

Import validation functions from ``service.combat_rules.validator``. Importing this
package itself performs no filesystem access and starts no application services.
"""

CONTRACT_VERSION = "1.2.0"
RULESET_VERSION = "1.0.0"
DEFINITION_VERSION = "1.0.0"
INTERPRETER_VERSION = "1.0.0"
SPATIAL_CONTRACT_VERSION = "1.2.0"
COST_INTERPRETER_VERSION = "1.1.0"
