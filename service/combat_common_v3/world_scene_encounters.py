"""Finite current module/contact encounters from retained scene instances."""
from copy import deepcopy
from service.combat_rules.validator import fingerprint
from . import ABSTRACT_PROFILE, RUNTIME_VERSION, EXECUTION_PROFILE
from .contracts import exact, identity, need
from . import world_scenes, source_creatures

MODULE_IDS = {'stormwreck.shipwreck.captain', 'stormwreck.shipwreck.lower', 'stormwreck.shipwreck.harpy'}


def _selection(pack):
    return {'runtime_version': RUNTIME_VERSION, 'execution_profile': EXECUTION_PROFILE,
            'content_pin': pack.pin['content_fingerprint'], 'spatial_profile': ABSTRACT_PROFILE}


def _setup(world, ids, *, contact=False):
    if world['spatial']['profile_id'] == ABSTRACT_PROFILE:
        setup = deepcopy(world['spatial']['source']['declaration']['setup'])
        offsets = world['spatial']['authority']['route']['offsets_u']
    else:
        setup = deepcopy(world['spatial']['source']['declaration']['story_source']['abstract_setup'])
        offsets = setup['offsets_u']
    setup['offsets_u'] = {aid: offsets[aid] for aid in ids}
    setup['known_by'] = {aid: sorted(ids) for aid in ids}
    meta = setup['world_scene']
    meta['unrecognized_actor_ids'] = [] if contact else [aid for aid in world['scene_source']['scene']['unrecognized_actor_ids'] if aid in ids]
    if contact: meta['contact_source'] = deepcopy(world['scene_source']['scene']['contact_source'])
    return setup


def _source(party, world, pack, scope, enemy_ids, module, placement, *, contact=False):
    scene = world['scene_source']['scene']; ids = sorted({u['entity_id'] for u in party.values()} | set(enemy_ids))
    statblocks = {value: key for key, value in source_creatures.KEYS.items()}
    enemies = [{'actor_id': aid, 'statblock': statblocks[scene['actors'][aid]['source']['profile']['template_key']]} for aid in enemy_ids]
    setup = _setup(world, ids, contact=contact)
    return {'contract_version': 'common-world-encounter-source/1', 'selection': _selection(pack),
            'encounter': {'enemies': enemies}, 'spatial_source': {'source_ref': setup['source_ref'],
                'before_world_fingerprint': fingerprint(world), 'abstract_setup': setup, 'positions': None, 'scenario_id': None},
            'module_encounter': module, 'placement': placement}


def current(host_state, party, world, pack, scope, pending_id=None, pending_source=None):
    need(world_scenes.enabled(pack) and world['scene_source'].get('kind') == 'world_scene'
         and exact(world['scene_source']['scope'], scope), 'WORLD_ENCOUNTER_SOURCE', 'An actual current authored world scene is required')
    context = world_scenes.context(party, world, host_state.get('combat_runtime'), pack, scope)
    world_scenes.project_pending(context, host_state); scene = context['world_scene']
    pending = scene['encounter_sources'].get(pending_id)
    need(pending is not None and pending.get('encounter_id') in MODULE_IDS
         and (pending_source is None or exact(pending_source, pending)),
         'WORLD_ENCOUNTER_SOURCE', 'The exact current B encounter descriptor must remain retained')
    facts = (host_state.get('stormwreck_play') or {}).get('facts', {})
    need('encounter.link.' + pending_id not in facts and 'encounter.cleared.' + pending['encounter_id'] not in facts,
         'WORLD_ENCOUNTER_ALREADY_BOUND', 'This actual threat is already linked or resolved')
    need(pending['game_id'] == scope['game_id'] and pending['branch_id'] == scope['branch_id']
         and pending['location_id'] == world['scene_source']['location_id'] and pending['room_id'] == world['scene_source']['room_id'],
         'WORLD_ENCOUNTER_SOURCE', 'The same threat instance must be at this actual current arrival')
    role = next((r for r in pack.source_material['world_transit']['traversal_policy']['encounters'] if r['id'] == pending['encounter_id']), None)
    need(role is not None and exact(role['roster'], pending['roster']) and exact(role['source'], pending['source']),
         'WORLD_ENCOUNTER_SOURCE', 'The installed finite encounter roster/source is required')
    owners = [r['receipt'] for r in (host_state.get('stormwreck_play') or {}).get('requests', {}).values()
              if r.get('receipt', {}).get('receipt_id') == pending['owner_receipt_id']]
    need(len(owners) == 1 and pending in owners[0].get('result', {}).get('pending_encounters', []),
         'WORLD_ENCOUNTER_SOURCE', 'The original B owner must retain this exact pending descriptor')
    actual = {aid: scene['actors'][aid]['source']['profile']['template_key'] for aid, pid in scene.get('actor_pending', {}).items() if pid == pending_id}
    wanted = sorted(row['template_key'] for row in pending['roster'] for _ in range(row['count']))
    need(sorted(actual.values()) == wanted and all(not scene['actors'][aid]['body']['death']['dead'] for aid in actual),
         'WORLD_ENCOUNTER_SOURCE', 'The same complete living current encounter actors are required; a source cannot respawn them')
    for row in pending['roster']:
        need(row['template_fingerprint'] == fingerprint(pack.source_material['templates'][row['template_key']]),
             'WORLD_ENCOUNTER_SOURCE', 'The pending actor uses its actual installed template')
    module = {'id': pending_id, 'encounter_id': pending['encounter_id'], 'source_policy_sha256': pending['source_policy_sha256'],
              'location_id': pending['location_id'], 'room_id': pending['room_id']}
    placement = {'adoption_id': scene['adoption_id'], 'scene_instance_id': scene['instance_id'],
                 'source_key': scene['scene_key'], 'pending_owner_receipt_id': pending['owner_receipt_id']}
    if 'layout_key' in scene['rule']:placement['layout_key']=scene['rule']['layout_key']
    # Only metadata derived from the actual B descriptor is added to setup;
    # positions and HP still come from the unchanged C scene instance.
    return _source(party, world, pack, scope, sorted(actual), module, placement)


def world_encounter_source(host_state, pack, *, scope, pending_id, pending_source=None, spatial_profile=None):
    from .world_authority import require_world
    world, _ = require_world(host_state, pack, scope)
    if not world_scenes.enabled(pack):
        from .world_encounters import current as retained_c4
        return retained_c4(host_state, host_state['party'], world, pack, scope, pending_id)
    value = current(host_state, host_state['party'], world, pack, scope, pending_id, pending_source)
    if spatial_profile == 'layered_2d.v1':
        from .ship_story import option
        value, reason = option(host_state, world, pack, value)
        need(value is not None, 'WORLD_MODE_PLACEMENT_REQUIRED', reason)
    return value


def contact_begin_available(host_state, pack, *, scope, fixture_id):
    from .world_authority import require_world
    world, _ = require_world(host_state, pack, scope)
    source = world['scene_source']; scene = source.get('scene') or {}
    return bool(source.get('kind') == 'world_scene' and scene.get('author_fixture_id') == fixture_id
                and scene.get('contact_source') is not None and not scene.get('contact_combat_id'))


def contact_current(host_state, party, world, pack, scope, fixture_id):
    declaration = (host_state.get('campaign') or {}).get('author_initial_source') or {}
    from .world_items import author_fixture_spec
    need(declaration.get('contract_version') == 'host-author-initial-source/1' and declaration.get('fixture_id') == fixture_id
         and declaration.get('content_pin') == pack.pin['content_fingerprint']
         and exact(declaration.get('definition'), author_fixture_spec(pack, fixture_id=fixture_id)),
         'CONTACT_SOURCE', 'The actual new-game author declaration must own this contact fixture')
    scene = world['scene_source'].get('scene') or {}
    need(scene.get('author_fixture_id') == fixture_id and scene.get('contact_source') is not None and not scene.get('contact_combat_id'),
         'CONTACT_APPROACH_REQUIRED', 'First actually relocate to the declared approach; this contact cannot be opened again')
    source = scene['contact_source']; source_id = source['stationary_actor_ids'][0]
    need(source_id in scene['actors'] and scene['actors'][source_id]['source']['profile']['template_key'] == 'stormwreck_violet_fungus'
         and not scene['actors'][source_id]['body']['death']['dead'], 'CONTACT_SOURCE', 'The same actual stationary fungus instance is required')
    placement = {'adoption_id': scene['adoption_id'], 'scene_instance_id': scene['instance_id'], 'contact_source': deepcopy(source)}
    return _source(party, world, pack, scope, [source_id], None, placement, contact=True)


def prepare_contact_begin(host_state, pack, *, scope, request_id, fixture_id, provider):
    from .world_authority import require_world
    from .world_lifecycle import prepare_next_begin
    world, _ = require_world(host_state, pack, scope)
    source = contact_current(host_state, host_state['party'], world, pack, scope, fixture_id)
    proposal = prepare_next_begin(host_state, pack, scope=scope, request_id=request_id, selection=source['selection'],
        encounter=source['encounter'], spatial_source=source['spatial_source'], provider=provider, _contact_fixture=fixture_id)
    return proposal['built']
