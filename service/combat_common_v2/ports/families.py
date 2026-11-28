"""Reuse the exact adopted restore-HP code object with fixed local ports."""
from types import FunctionType
from service.combat_runtime import families as source

_globals = dict(source.__dict__)
_globals['__package__'] = 'service.combat_common_v2.ports'
_globals['__spec__'] = None
execute_restore_hp = FunctionType(source.execute_restore_hp.__code__, _globals,
    'execute_restore_hp', source.execute_restore_hp.__defaults__)
assert execute_restore_hp.__code__ is source.execute_restore_hp.__code__
