"""Small checks for installed mechanical data; authoring files are not inputs."""
from copy import deepcopy

from service.combat_rules.validator import (definition_content_fingerprint, rules_pin, fingerprint,
    pin_from_content_manifest, validate_document)
from service.combat_rules.bp_b.catalogue import resolve_pointer, value_fingerprint
from .common import require
from .content import read_source_bytes


POLICY_FIELDS = {'budget_supported', 'class_pool', 'first_attack', 'known_spell_required',
    'matrix_row', 'minimum_slot', 'operation', 'required_capability', 'roll_method', 'source_occurrence_ids'}
POLICY_OPERATIONS = {'spend', 'begin_attack', 'dash', 'action_surge', 'end_turn',
    'simple_interaction', 'additional_interaction'}


def _definition_view(definition, manifest):
    """Use the BP DTO vocabulary for common's one existing movement extension.

    This copy only adapts schema validation. Original definition identity and
    the common proof/cost executor remain unchanged.
    """
    view = {**deepcopy(definition), 'rules': rules_pin()}
    templates = view.get('cost_templates')
    if definition['definition_id'] == 'action.move' and type(templates) is list and any(
            type(row) is dict and row.get('rule_ref') == 'cost.common_movement.v1' for row in templates):
        expected = {'amount': None, 'calculation': 'rule', 'cost_id': 'cost.movement',
            'debit_phase': 'movement_boundary', 'interruption_policy': 'retain_paid', 'kind': 'movement',
            'resource_selector': {'namespace': 'turn', 'resource_id': 'movement', 'type': 'actor'},
            'rule_ref': 'cost.common_movement.v1'}
        effects = definition.get('effects')
        binding = next((row for row in manifest['effects'] if row['effect_id'] == 'runtime.move'), None)
        require(templates == [expected] and definition.get('costs') == []
                and type(effects) is list and len(effects) == 1
                and effects[0].get('effect_id') == 'runtime.move' and effects[0].get('resolver_id') == 'common.move.v2'
                and binding is not None and binding.get('resolver_id') == 'common.move.v2'
                and binding.get('resolver_version') in ('2.1.0', '2.2.0'),
                'COMMON_MOVE_DEFINITION', 'Common movement requires its exact existing source-cost and built-in operation')
        templates[0]['rule_ref'] = 'cost.path_movement.v1'
    return view


def definitions(manifest, bodies):
    """Keep saved content identity and the existing definition DTO checks."""
    require(type(bodies) in (dict, list), 'DEFINITION_SET', 'Installed definitions must be a mapping or list')
    values = list(bodies.values()) if type(bodies) is dict else bodies
    declared = {row['definition_id']: row for row in manifest['definitions']}
    require(len(declared) == len(manifest['definitions']), 'DEFINITION_DUPLICATE', 'Definition IDs must be unique')
    pin = pin_from_content_manifest(manifest); result = {}
    for body in values:
        require(type(body) is dict and 'rules' not in body and type(body.get('definition_id')) is str,
                'DEFINITION_INVALID', 'Installed definition body required')
        did = body['definition_id']; definition = {**deepcopy(body), 'rules': pin}
        require(did not in result and declared.get(did) == {'definition_id': did,
            'definition_version': body.get('definition_version'),
            'content_fingerprint': definition_content_fingerprint(definition)},
            'DEFINITION_BYTES', 'Installed definition differs from its declared content identity')
        require(not validate_document(_definition_view(definition, manifest)),
                'DEFINITION_INVALID', 'Installed definition failed its mechanical DTO')
        if type(bodies) is dict:
            require(bodies.get(did) == body, 'DEFINITION_SET', 'Definition mapping key differs from its ID')
        result[did] = definition
    require(set(result) == set(declared), 'DEFINITION_SET', 'Installed definition inventory is incomplete')
    return result


def policies(values, defined):
    require(type(values) is dict and set(values) == set(defined), 'BUDGET_POLICY',
            'Every installed definition needs its own budget policy')
    for policy in values.values():
        require(type(policy) is dict and set(policy) == POLICY_FIELDS,
                'BUDGET_POLICY', 'Closed installed budget policy required')
        require(all(type(policy[key]) is bool for key in ('budget_supported', 'first_attack', 'known_spell_required'))
                and type(policy['minimum_slot']) is int and 0 <= policy['minimum_slot'] <= 9
                and policy['operation'] in POLICY_OPERATIONS | {None}
                and policy['roll_method'] in ('d20', 'jiaobei', None)
                and type(policy['source_occurrence_ids']) is list
                and all(type(ref) is str for ref in policy['source_occurrence_ids'])
                and type(policy['matrix_row']) is str
                and (policy['required_capability'] is None or type(policy['required_capability']) is str),
                'BUDGET_POLICY', 'Installed budget facts have invalid types or operations')
        pool = policy['class_pool']
        require(pool is None or type(pool) is list and len(pool) == 2
                and all(type(part) is str and part for part in pool),
                'BUDGET_POLICY', 'A class pool needs its actual namespace and resource')


def operations(values, defined, fixed, spell_names, *, connections=False):
    """Only code-owned bindings can enable a resolver; data selects no import."""
    require(type(values) is dict and set(values) <= set(defined), 'UNKNOWN_RESOLVER',
            'Installed operation refers to an absent definition')
    for did, operation in values.items():
        expected = fixed.get(did) or spell_names.get(defined[did]['display_name'])
        if expected is None and connections and did.startswith('action.connection.'):
            expected = 'layer_connection'
        require(expected is not None and operation == expected, 'UNKNOWN_RESOLVER',
                'Installed definition has no matching built-in operation: ' + did)


def rule_data(value):
    require(type(value) is dict and value.get('format_version') == '1.0.0'
            and all(type(value.get(key)) is dict for key in ('classes', 'races', 'full_slots',
                'monk_speed_bonus_u', 'extra_turn_sources', 'policies')),
            'RULE_DATA', 'Installed class, race and resource tables are incomplete')
    for race in value['races'].values():
        require(type(race) is dict and type(race.get('speed_u')) is int and race['speed_u'] >= 0
                and type(race.get('subraces')) is list and all(type(s) is str for s in race['subraces']),
                'RULE_DATA', 'Race movement and subrace references must be explicit')
    for cls in value['classes'].values():
        require(type(cls) is dict and cls.get('caster') in ('none', 'full', 'half', 'third', 'pact')
                and type(cls.get('subclasses')) in (list, dict), 'RULE_DATA',
                'Installed class casting and subclass tables are invalid')
    def slots(table):
        require(type(table) is dict, 'RULE_DATA', 'Slot table must be a mapping')
        for level, counts in table.items():
            require(type(level) is str and level.isdigit() and 0 <= int(level) <= 20
                    and type(counts) is dict and all(type(k) is str and k.isdigit() and 1 <= int(k) <= 9
                    and type(n) is int and 0 <= n <= 99 for k, n in counts.items()),
                    'RULE_DATA', 'Slot levels and capacities must be bounded integers')
    slots(value['full_slots'])
    for cls in value['classes'].values():
        if 'spell_slots' in cls: slots(cls['spell_slots'])


def references(value, pack):
    """Resolve existing semantic references inside the installed source snapshots."""
    if type(value) is list:
        for child in value: references(child, pack)
    elif type(value) is dict:
        if 'source_path' in value and 'pointer' in value:
            require(type(value['source_path']) is str and type(value['pointer']) is str,
                    'SOURCE_REFERENCE', 'Installed source reference needs a path and pointer')
            actual = resolve_pointer(read_source_bytes(pack.source_bytes(value['source_path'])), value['pointer'])
            if 'value_fingerprint' in value:
                require(value_fingerprint(actual) == value['value_fingerprint'], 'SOURCE_REFERENCE',
                        'Installed source occurrence differs from its adopted value')
        for child in value.values(): references(child, pack)


def common_sources(value, legacy, runtime_version):
    required = {'ghoul', 'ghoul_fingerprint', 'selected_recipes', 'templates', 'selected_party', 'selected_spells'}
    if runtime_version == '2.2.0':
        required |= {'world_adoptions', 'world_operation_source_table', 'world_operation_policy_sha256',
                     'world_transit', 'c4_encounter'}
    allowed = [required]
    if runtime_version == '2.2.0': allowed.append(required | {'selected_abilities'})
    if runtime_version == '2.2.0': allowed.append(required | {'selected_abilities', 'world_spells_passives'})
    require(type(value) is dict and set(value) in allowed, 'COMMON_SOURCE', 'Installed common source set is incomplete')
    party = value['selected_party']; spells = value['selected_spells']
    require(type(party) is dict and type(party.get('party')) is dict and bool(party['party'])
            and type(spells) is dict and type(spells.get('spells')) is dict,
            'COMMON_SOURCE', 'Installed selected party and spells are required')
    original = read_source_bytes(legacy.source_bytes('spells5e.json'))
    for actor in party['party'].values():
        require(type(actor) is dict and type(actor.get('name')) is str and type(actor.get('spells')) is list
                and all(type(name) is str and name in original for name in actor['spells']),
                'COMMON_SOURCE', 'Selected actor refers to an absent spell source')
    require(all(name in original and record == original[name] for name, record in spells['spells'].items()),
            'COMMON_SOURCE', 'Installed selected spell material differs from its actual source')
    selected = [actor for actor in party['party'].values() if actor['name'] == 'Ada']
    require(len(selected) == 1 and set(spells['spells']) == set(selected[0]['spells']),
            'COMMON_SOURCE', 'Installed selected spell inventory is incomplete')
    require(value['ghoul'] == value['templates'].get('stormwreck_ghoul')
            and value['ghoul_fingerprint'] == fingerprint(value['ghoul']),
            'COMMON_SOURCE', 'Installed ghoul template identity differs')
    require(value['templates'].get('stormwreck_zombie_2014') == legacy.adopted['templates']['stormwreck_zombie_2014'],
            'COMMON_SOURCE', 'Installed zombie adoption differs from its actual source template')
    references(value, legacy)
    if runtime_version == '2.2.0':
        table = value['world_operation_source_table']
        revisions = {'7d1077483c6b8083924dd9d1da52db5bde0eee55d1626b7538231be32fa09e56': 25,
                     '62e4e10b78d4c69eb8d49be9f85f46a3147dc89af4c51f410c991673ab211f28': 29,
                     'stormwreck.world-operations.20261029.1': 40,
                     'stormwreck.world-operations.20261029.2': 41}
        revision = value['world_operation_policy_sha256']
        require(type(table) is dict and table.get('schema') == 'stormwreck-world-operation-sources/1'
                and type(table.get('rows')) is list and revision in revisions and len(table['rows']) == revisions[revision]
                and len({(r['operation_key'], r['source_key']) for r in table['rows']}) == len(table['rows'])
                and all(type(r.get('duration_seconds')) is int and r['duration_seconds'] >= 0
                        or revision in ('stormwreck.world-operations.20261029.1','stormwreck.world-operations.20261029.2')
                        and (r.get('operation_key'),r.get('source_key')) in ({('relocate','action.world_relocate')}
                             | ({('survival_wait','survival.world_wait')} if revision == 'stormwreck.world-operations.20261029.2' else set()))
                        and r.get('duration_kind') == 'owner_derived' and r.get('duration_seconds') is None for r in table['rows']),
                'COMMON_SOURCE', 'Installed world operations need unique sources and actual durations')
        if 'selected_abilities' in value:
            require(value['selected_abilities'].get('contract_version') == 'common-selected-abilities/1'
                    and (value['selected_abilities'].get('world_operation_revision') == revision and revisions[revision] == 29
                         or 'world_spells_passives' in value and revision in ('stormwreck.world-operations.20261029.1','stormwreck.world-operations.20261029.2')
                         and value['selected_abilities'].get('world_operation_revision') ==
                         '62e4e10b78d4c69eb8d49be9f85f46a3147dc89af4c51f410c991673ab211f28'),
                    'COMMON_SOURCE', 'Selected abilities need their actual published time/source adoption')
        if 'world_spells_passives' in value:
            adopted = value['world_spells_passives']
            require(adopted.get('contract_version') == 'common-world-spells-passives/1'
                    and adopted.get('adoption_id') == 'root.world-spells-passives.20261029'
                    and adopted.get('world_operation_revision') == revision
                    and set(value['templates']) == {'stormwreck_zombie_2014', 'stormwreck_ghoul',
                        'stormwreck_kobold', 'stormwreck_harpy', 'stormwreck_violet_fungus'}
                    and type(adopted.get('scenes')) is dict and type(adopted.get('author_fixtures')) is dict,
                    'COMMON_SOURCE', 'Installed world spells need their finite scene, passive and creature sources')
            for key in ('stormwreck_kobold', 'stormwreck_harpy', 'stormwreck_violet_fungus'):
                template = value['templates'][key]; stats = template.get('reference_statistics', {})
                require(template.get('editorial_template_key') == key and type(stats.get('hit_points')) is int
                        and stats['hit_points'] > 0 and type(stats.get('ability_scores')) is dict
                        and set(stats['ability_scores']) == {'STR','DEX','CON','INT','WIS','CHA'},
                        'COMMON_SOURCE', 'Actual full installed creature body and ability scores required')
        require(value['world_transit'].get('contract_version') == 'common-world-transit-adoption/1'
                and value['c4_encounter'].get('contract_version') == 'stormwreck-C4-abstract-arrival/1',
                'COMMON_SOURCE', 'Installed world transit and C4 adoption versions are unsupported')
