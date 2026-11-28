"""Small shared execution guards; no I/O or saved-state authority."""
from copy import deepcopy

from service.combat_rules.validator import fingerprint, validate_document


class RuntimeRule(ValueError):
    def __init__(self, code, message):
        self.code = code
        super().__init__(message)


def require(condition, code, message):
    if not condition:
        raise RuntimeRule(code, message)


def identity(prefix, value):
    return prefix + "." + fingerprint(value)[7:39]


def shared(document, pack):
    issues = validate_document(document, installed_content=pack.installation)
    require(not issues, "CONTRACT_INVALID", "; ".join(i.code + ":" + i.path for i in issues[:6]))
    return document


def copied(value):
    return deepcopy(value)
