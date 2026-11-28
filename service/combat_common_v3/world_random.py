"""Explicit world random tape. Validation reuses facts, never a producer."""
from copy import deepcopy
from service.combat_runtime.randomness import FixedRandom, outcome
from .contracts import closed, exact, identity, need


class Tape:
    def __init__(self, scope, request_id, *, provider=None, recorded=None, extend=False):
        self.scope, self.request_id = scope, request_id
        self.provider, self.supplied = provider, None if recorded is None else list(recorded)
        self.rows = []
        self.extend=extend

    def roll(self, key, spec):
        roll_id = identity('common.world_roll', [self.scope, self.request_id, key])
        if self.supplied is None or self.extend and not self.supplied:
            need(self.provider is not None, 'WORLD_RANDOM_REQUIRED', 'An explicit producer is required; no default random fallback')
            result = outcome(self.provider, spec)
        else:
            need(bool(self.supplied), 'WORLD_RANDOM_SOURCE', 'Exact original random fact is required')
            row = self.supplied.pop(0)
            closed(row, {'roll_id', 'key', 'spec', 'outcome'}, 'WORLD_RANDOM_SOURCE')
            need(row['roll_id'] == roll_id and row['key'] == key and exact(row['spec'], spec), 'WORLD_RANDOM_SOURCE', 'Random fact source/order differs')
            value = row['outcome']
            faces = value.get('faces', []) if spec['method'] == 'd20' else [f for group in value.get('groups', []) for f in group['faces']]
            cups = [value['code']] if spec['method'] == 'jiaobei' else []
            result = outcome(FixedRandom(faces, cups), spec)
            need(exact(result, value), 'WORLD_RANDOM_SOURCE', 'Random outcome differs from its original fixed facts')
        row = {'roll_id': roll_id, 'key': key, 'spec': deepcopy(spec), 'outcome': deepcopy(result)}
        need(not any(old['roll_id'] == roll_id for old in self.rows), 'WORLD_RANDOM_SOURCE', 'One original fact per key')
        self.rows.append(row)
        return result, roll_id

    def finish(self):
        need(self.supplied is None or not self.supplied, 'WORLD_RANDOM_SOURCE', 'Orphan random facts are not accepted')
        return deepcopy(self.rows)
