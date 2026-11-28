"""Typed wire structure. Replay/source validators own cross-document meaning."""
from functools import lru_cache

from jsonschema import Draft202012Validator
from service.combat_rules.validator import load_schema
from .contracts import need, closed, uint, document, ID

INTEGERS = set("revision scene_revision expected_revision based_on_revision committed_revision knowledge_revision distance_u movement_spent_u movement_cost_u seq elapsed_ms round_duration_ms round units_per_ft raw_amount amount hp_before hp_after temp_before temp_after remaining_turns expires_elapsed_ms movement_speed_u round_first_seq".split())
ARRAYS = set("costs legal_target_ids legal_object_ids known_risks missing_choices reasons check_methods bindings boundaries known_boundaries processed_boundary_event_ids processed_event_ids executed_phases paid_costs roll_refs continuation_stack pending_window_ids responders events participants shared_groups budgets slices regions entities relations known_spells pending_options mechanical_log budget_history damage_resolutions frames presentations pending_turn_hooks".split())
ARRAYS.update({"slot_resources", "item_resources"})
OBJECTS = set("scope rules target choices order identity budget_quote public_identity authority_before scene_identity budget slot_resources item_resources proof authority map_runtime movement_records source cursor trigger response intent context facts weapon payload receipt_after spatial actors actor_origins budget_origins initial_resource_import effects random_facts action_inputs receipts windows responses frame_history cost_contexts command_records reaction_policies combat clock read_gate knowledge map_display own_budget own_body outcome budget_fingerprints movement area spatial_plan map_path map_cursor".split())
NULLABLE = set("budget_quote spatial_plan area cursor waiting_boundary parent_frame_id parent_window_id map_path map_cursor authority map_runtime path path_request movement_profile proof outcome receipt_after selected_response closed_event_id removed_event_id parent_frame_id selected_actor_id active_group_id selection_authority pending_root_action_id narrative_generation_id".split())
NULLABLE.update({"movement", "option_id", "child_action_id", "path_fingerprint", "map_display"})
TEXT = set("kind contract_version format_version execution_profile request_id actor_id target_id turn_token definition_id definition_version preview_id intent_fingerprint definition_content_fingerprint budget_fingerprint context_fingerprint quote_id quote_fingerprint context_id profile_id observer_id spatial_fingerprint source_fingerprint source_ref plan_fingerprint checkpoint_fingerprint cursor_fingerprint window_id root_action_id continuation_frame_id frame_id action_id phase operation step status damage_id source_actor_id damage_type attack_roll_ref damage_roll_ref event_id applied_event_id condition transaction_id before_fingerprint after_fingerprint combat_id recovery_status stage knowledge_source".split())
TEXT.update({"decision", "selection_authority", "spatial_profile"})
OBJECTS.update({"interpreter", "selected_response", "side_effects", "event_range", "round_read_gate", "command"})
OBJECTS.update({'damage_scale', 'zero_hp_replacement'})
NULLABLE.add('zero_hp_replacement')
OBJECTS.update({'resolution', 'packet', 'packet_binding', 'parameters', 'expiry'})
OBJECTS.update({'dimensions', 'origin', 'geometry'})
OBJECTS.add('effect_regions')
ARRAYS.add('region_triggers')
ARRAYS.update({'source_roll_refs', 'reductions'})
ARRAYS.add('known_features')
TEXT.update({'recipe_key', 'dependent_on'})
TEXT.add('area_kind')
ARRAYS.update({'candidate_entity_ids', 'covered_entity_ids'})
NULLABLE.add('geometry')
NULLABLE.update({'weapon', 'attack_roll_ref', 'condition', 'concentration_owner_id', 'dependent_on'})


def properties(kind, fields):
    result = {}
    for field in fields:
        if field == "kind": result[field] = {"const": kind}
        elif field == "contract_version": result[field] = {"const": "common-combat/2"}
        elif field in INTEGERS: result[field] = {"type": "integer", "minimum": 0, "maximum": 10_000_000}
        elif field in ("legal", "critical", "geometry_omitted"): result[field] = {"type": "boolean"}
        elif field in ARRAYS: result[field] = {"type": "array", "maxItems": 100_000}
        elif field == "outcome" and kind == "CommonActionFrame": result[field] = {"type": "string", "enum": ["succeeded", "interrupted"]}
        elif field in OBJECTS or field == "waiting_boundary": result[field] = {"type": "object", "maxProperties": 100_000}
        elif field in ("path", "path_request", "movement_profile"): result[field] = {"type": "null"}
        else:
            need(field in TEXT or field.endswith("_fingerprint") or field.endswith("_id"), "COMMON_SCHEMA", "Unregistered typed field: " + field)
            result[field] = {"type": "string", "minLength": 1, "maxLength": 2048}
        if field in NULLABLE and result[field].get("type") != "null":
            result[field] = {"oneOf": [result[field], {"type": "null"}]}
    return result


@lru_cache(maxsize=1)
def _bp_schema(): return load_schema()


@lru_cache(maxsize=32)
def _bp_validator(name):
    return Draft202012Validator({"$ref": "#/$defs/" + name, "$defs": _bp_schema()["$defs"]})


def bp(value, name):
    error = next(_bp_validator(name).iter_errors(value), None)
    need(error is None, "COMMON_NESTED_CONTRACT", "Exact shared " + name + " shape required" + (": " + "/".join(map(str, error.absolute_path)) if error else ""))


def ids(value):
    need(type(value) is list and len(value) <= 100_000 and all(type(x) is str and ID.fullmatch(x) for x in value)
         and len(value) == len(set(value)), "COMMON_NESTED_CONTRACT", "Unique typed identities required")


def boundary(value, *, public=False):
    closed(value, {"type", "subject_id", "distance_u"} | (set() if public else {"event_id"}))
    need(value['type'] in ('opportunity', 'enter', 'exit') and uint(value['distance_u']) and type(value['subject_id']) is str,
         'MISSING_RESOLVER', 'Only actual typed opportunity/region boundaries are bound')


def weapon(value):
    closed(value, {"dice", "attack_modifier", "damage_modifier", "damage_type", "reach_u", "on_hit", "disadvantage"})
    need(type(value["attack_modifier"]) is type(value["damage_modifier"]) is int and uint(value["reach_u"])
         and type(value["disadvantage"]) is bool and value["on_hit"] in (None, "ghoul_paralysis")
         and type(value["dice"]) is str and type(value["damage_type"]) is str, "COMMON_WEAPON_CONTRACT", "Exact source weapon facts required")


def facts(value):
    need(type(value) is dict and set(value) in (set(), {'weapon'}, {'weapon','attack_reasons'}, {'source_action'}, {'spell'}, {'spell', 'family_recipe'}, {'spell', 'area'}, {'illusion'}, {'selected_ability'}, {'jump'}), "COMMON_ACTION_FACTS", "Closed source action facts required")
    if 'attack_reasons' in value:
        closed(value['attack_reasons'],{'higher','lower','filtered'})
        need(all(type(rows) is list and all(type(row) is str for row in rows) for rows in value['attack_reasons'].values()),'COMMON_ACTION_FACTS','Actual source advantage reasons required')
    if 'source_action' in value:need(type(value['source_action']) is dict,'COMMON_ACTION_FACTS','Actual source action facts required')
    if 'jump' in value: need(type(value['jump']) is dict and uint(value['jump'].get('range_u')), 'JUMP_SOURCE_REQUIRED','Actual selected jump source facts required')
    if 'selected_ability' in value:
        need(type(value['selected_ability']) is dict and type(value['selected_ability'].get('actor_id')) is str,
             'COMMON_ACTION_FACTS', 'Actual owned selected-ability source required')
    if "weapon" in value: weapon(value["weapon"])
    if 'spell' in value:
        closed(value['spell'], {'operation', 'source_name', 'casting', 'maximum_range_u'})
        closed(value['spell']['casting'], {'ability', 'modifier', 'save_dc', 'source'})
        need(value['spell']['casting']['ability'] in ('int', 'wis', 'cha') and type(value['spell']['casting']['modifier']) is int
             and uint(value['spell']['casting']['save_dc']), 'COMMON_ACTION_FACTS', 'Exact actual casting source required')
    if 'family_recipe' in value:
        from jsonschema import Draft202012Validator
        from service.combat_runtime.families import RECIPE_SCHEMA
        need(not list(Draft202012Validator(RECIPE_SCHEMA).iter_errors(value['family_recipe'])), 'COMMON_ACTION_FACTS', 'Exact original closed restore-HP recipe required')
    if 'area' in value: document(value['area'], 'CommonAreaProof')
    if 'illusion' in value:
        closed(value['illusion'], {'effect_id', 'dc', 'modifier'})
        need(type(value['illusion']['modifier']) is int and uint(value['illusion']['dc']), 'COMMON_ACTION_FACTS', 'Actual saved Investigation modifier and source DC required')


def move(value):
    closed(value, {"direction", "displacement_u", "destination"} | (set(value) & {'mode','connection_id'}))
    if 'connection_id' in value:
        need('mode' not in value and value['direction']=='connection' and value['displacement_u'] is value['destination'] is None
            and type(value['connection_id']) is str and ID.fullmatch(value['connection_id']),
            'COMMON_MOVE_COMMAND','One actual paid map connection required')
        return
    if value['destination'] is not None:
        need('mode' not in value and value['direction'] is value['displacement_u'] is None,
            'COMMON_MOVE_COMMAND','Point movement retains one complete supported map destination')
        bp(value['destination'],'Position')
        return
    if 'mode' in value: need(value['mode'] == 'jump', 'COMMON_MOVE_COMMAND', 'Only the fixed selected jump mode is connected')
    need(value["direction"] in ("approach", "withdraw") and uint(value["displacement_u"]) and value["displacement_u"] > 0
         and value["destination"] is None, "COMMON_MOVE_COMMAND", "Exact relational movement command required")


def _typed(value, kind):
    from .contracts import FIELDS
    for field, spec in properties(kind, FIELDS[kind]).items():
        if "const" in spec: continue
        item = value[field]
        if item is None and field in NULLABLE: continue
        typ = spec.get("type") or spec["oneOf"][0]["type"]
        expected = {"integer": int, "array": list, "object": dict, "string": str, "boolean": bool, "null": type(None)}[typ]
        need(type(item) is expected, "COMMON_FIELD_TYPE", "Exact " + typ + " required: " + field)
        if typ == "integer": need(uint(item), "COMMON_INTEGER", "Bounded exact integer required: " + field)
        elif typ in ("array", "object"): need(len(item) <= 100_000, "COMMON_SIZE", "Bounded collection required: " + field)
        elif typ == "string": need(0 < len(item) <= 2048, "COMMON_SIZE", "Bounded text required: " + field)


def check(value, kind):
    _typed(value, kind)
    if "rules" in value: bp(value["rules"], "RulesPin")
    if kind == 'CommonAreaProof':
        ids(value['candidate_entity_ids']); ids(value['covered_entity_ids'])
        need(value['area_kind'] in ('cloud_daggers', 'faerie_fire', 'minor_illusion')
             and set(value['covered_entity_ids']) <= set(value['candidate_entity_ids']), 'AREA_SOURCE_REQUIRED', 'Closed selected-source area kind/members required')
        if value['origin'].get('kind') == 'source_route_origin':
            closed(value['origin'], {'kind', 'route_id', 'offset_u', 'support_id', 'elevation_u', 'source_ref'})
            need(type(value['origin']['offset_u']) is type(value['origin']['elevation_u']) is int and value['geometry'] is None,
                 'AREA_SOURCE_REQUIRED', 'Abstract source origin is scalar, not map geometry')
        else:
            closed(value['origin'], {'kind', 'position'})
            need(value['origin']['kind'] == 'layered_supported_origin', 'AREA_SOURCE_REQUIRED', 'Actual installed layered origin required')
            bp(value['origin']['position'], 'Position')
            if value['geometry'] is not None: bp(value['geometry'], 'Area')
    elif kind == "CommonActionIntent":
        from .map_actions import anchor_point,point_anchor
        target=value['target'];selected=target.get('entity_ids',[])
        point=anchor_point(selected[0]) if type(selected) is list and len(selected)==1 else None
        if point is not None:
            closed(target,{'type','entity_ids'})
            need(target['type']=='entities' and value['definition_id'].startswith('spell.') and selected[0]==point_anchor(point),
                'AREA_SOURCE_REQUIRED','Only the selected source spell may bind a supported map-point anchor')
            bp(point,'Position')
        else:bp(target, "TargetSelection")
        choices = value['choices']; extras = set(choices) & {'enabled', 'weapon_instance_ids'}
        bp({key: item for key, item in choices.items() if key not in extras}, 'Choices')
        need(not extras or extras == {'enabled'} and value['definition_id'] == 'action.bardic_roll' and type(choices['enabled']) is bool
             or extras == {'weapon_instance_ids'} and value['definition_id'] in ('action.equip.free', 'action.equip.main')
             and type(choices['weapon_instance_ids']) is list and all(type(v) is str for v in choices['weapon_instance_ids']),
             'COMMON_ACTION_FACTS', 'Only the actual selected configuration or carried equipment may extend choices')
        closed(value["order"], {"plan_id", "step_index", "previous_action_id"})
        need(value["order"] == {"plan_id": None, "step_index": 0, "previous_action_id": None}
             and type(value["order"]["step_index"]) is int, "MISSING_RESOLVER", "Only an actual single action is implemented")
        if value["movement"] is not None: move(value["movement"])
        need(value['movement'] is None or (value['movement'].get('mode') == 'jump') == (value['definition_id'] == 'action.jump'),
             'COMMON_MOVE_COMMAND','Only the actual jump definition may carry its fixed jump movement mode')
    elif kind == "CommonBudgetContext":
        bp(value["budget"], "TurnBudget"); document(value["scene_identity"], "CommonSpatialIdentity")
        need(value["path"] is value["path_request"] is value["movement_profile"] is None, "SPATIAL_PROFILE_MISMATCH", "Common context uses its actual versioned proof")
        if value["proof"] is not None: document(value["proof"], "CommonSpatialPlan")
    elif kind == "CommonBudgetQuote":
        document(value["scene_identity"], "CommonSpatialIdentity")
        closed(value["interpreter"], {"artifact_id", "version"})
        need(value["interpreter"] == {"artifact_id": "common.budget", "version": "common.budget.v1"} and value["path_fingerprint"] is None,
             "COMMON_QUOTE", "Exact shared budget interpreter and actual common proof required")
        for binding in value["bindings"]: bp(binding, "CostBinding")
    elif kind in ("CommonSpatialPlan", "CommonPublicSpatialPlan"):
        if kind == "CommonSpatialPlan":
            move(value["command"]); document(value["public_identity"], "CommonSpatialIdentity")
            before = value["authority_before"]
            closed(before, {"spatial", "actors", "factions", 'effect_regions', "movement_remaining_u", "state_revision", "at_event_seq"}
                | (set(before)&{'observer_entities'}))
            if 'observer_entities' in before:
                need(type(before['observer_entities']) is list,'COMMON_MOVE_PROOF','Actual observer entity snapshot required')
                for observation in before['observer_entities']:
                    closed(observation,{'entity_id','visibility','last_known_position','last_known_footprint'})
                    ids([observation['entity_id']]);bp(observation['last_known_position'],'Position')
                    need(observation['visibility'] in ('current','remembered'),'COMMON_MOVE_PROOF','Actual current or remembered observation required')
            need(all(uint(before[k]) for k in ("movement_remaining_u", "state_revision", "at_event_seq")), "COMMON_MOVE_PROOF", "Exact source checkpoints required")
            for actor in before["actors"].values(): closed(actor, {"source", "body"})
            for b in value["boundaries"]: boundary(b)
        else:
            document(value["identity"], "CommonSpatialIdentity")
            for b in value["known_boundaries"]: boundary(b, public=True)
        path=value['map_path']
        if path is not None and path.get('kind')=='common.connection-path/1':
            closed(path,{'kind','connection_id','label','start','end','distance_u','movement_cost_u','segments','connection'})
            ids([path['connection_id']]);bp(path['start'],'Position');bp(path['end'],'Position')
            need(uint(path['distance_u']) and path['distance_u']>0 and path['movement_cost_u']==path['distance_u']
                and path['segments']==[] and type(path['label']) is str and bool(path['label']),
                'COMMON_MOVE_PROOF','An adopted stair has two actual landings and one source-bound movement fee')
            row=path['connection']
            closed(row,{'connection_id','label','from_position','to_position','movement_cost_u','activation_radius_u','required_mode','source_position'}
                |(set(row)&{'cost_basis'}))
            for field in ('from_position','to_position','source_position'):bp(row[field],'Position')
            need(row['connection_id']==path['connection_id'] and row['movement_cost_u']==path['movement_cost_u']
                and uint(row['activation_radius_u']) and row['required_mode']=='walk',
                'COMMON_MOVE_PROOF','The selected actual stair recipe owns the connection path')
        elif path is not None:bp(path, "NavigationPath")
    elif kind == "CommonSpatialCursor":
        ids(value["processed_boundary_event_ids"])
        cursor=value['map_cursor']
        if cursor is not None and 'connection_id' in cursor:
            closed(cursor,{'connection_id','distance_u','position','processed_boundary_event_ids'})
            ids([cursor['connection_id']]);ids(cursor['processed_boundary_event_ids']);bp(cursor['position'],'Position')
            need(uint(cursor['distance_u']),'COMMON_SPATIAL_CURSOR','Actual source stair progress required')
        elif cursor is not None:bp(cursor, "PathCursor")
    elif kind in ("CommonActionFrame", "CommonContinuationFrame"):
        ids(value["processed_event_ids"])
        if value["cursor"] is not None: document(value["cursor"], "CommonSpatialCursor")
        if kind == "CommonActionFrame":
            document(value["intent"], "CommonActionIntent"); document(value["context"], "CommonBudgetContext"); facts(value["facts"])
            if value["waiting_boundary"] is not None: boundary(value["waiting_boundary"])
            for paid in value["paid_costs"]: bp(paid, "PaidCost")
            resolution(value['resolution'])
    elif kind == "CommonReactionWindow":
        closed(value["trigger"], {"event_id", "phase", "kind", "subject_id"})
        need((value['trigger']['kind'], value['trigger']['phase']) in {('opportunity', 'movement_boundary'), ('attack', 'before_attack_result'), ('check', 'before_check_result'), ('sneak', 'before_damage_roll'), ('damage', 'before_hp_commit'), ('bardic_attack', 'before_attack_result'), ('bardic_save', 'before_save_result')}, 'COMMON_WINDOW', 'Exact installed source trigger/phase required')
        for responder in value["responders"]:
            closed(responder, {"entity_id", "options"})
            need(type(responder["options"]) is list and len(responder["options"]) == 1, "COMMON_WINDOW", "One implemented source option required")
            for option in responder["options"]:
                closed(option, {"option_id", "definition_id", "policy", "action_intent", "context", "facts", "budget_quote", "costs", "uses_reaction_resource"})
                need(type(option['uses_reaction_resource']) is bool and option['uses_reaction_resource'] == (option['definition_id'] not in ('action.sneak_attack', 'action.bardic_use'))
                     and option['policy'] == 'ask', 'COMMON_WINDOW', 'Sneak has its actual limited quota, not a reaction debit')
                document(option["action_intent"], "CommonActionIntent"); document(option["context"], "CommonBudgetContext")
                document(option["budget_quote"], "CommonBudgetQuote"); facts(option["facts"])
                for cost in option["costs"]: bp(cost, "Cost")
        if value["selected_response"] is not None: document(value["selected_response"], "CommonReactionResponse")
    elif kind == "CommonReactionResponse":
        need(value["decision"] in ("accept", "decline") and (value["option_id"] is None) == (value["decision"] == "decline"), "COMMON_WINDOW", "Exact accepted option or decline required")
    elif kind == "CommonReactionResponseReceipt": document(value["response"], "CommonReactionResponse")
    elif kind == "CommonDamageResolution":
        if value['weapon'] is not None: weapon(value['weapon'])
        document(value['packet'], 'CommonDamagePacket')
        closed(value['damage_scale'], {'numerator', 'denominator'})
        need(type(value['damage_scale']['numerator']) is type(value['damage_scale']['denominator']) is int
             and value['damage_scale'] in ({'numerator': 1, 'denominator': 1}, {'numerator': 1, 'denominator': 2}), 'COMMON_DAMAGE', 'Exact full/half source damage scale required')
        if value['zero_hp_replacement'] is not None:
            row = value['zero_hp_replacement']
            closed(row, {'trait', 'template_fingerprint', 'dc', 'modifier', 'roll_ref', 'applied'})
            need(row['trait'] == 'undead_fortitude' and uint(row['dc']) and type(row['modifier']) is int and type(row['applied']) is bool,
                 'COMMON_DAMAGE', 'Exact source zero-HP replacement required')
    elif kind == 'CommonDamagePacket':
        ids(value['source_roll_refs'])
        closed(value['damage_scale'], {'numerator', 'denominator'})
        need(value['damage_scale'] in ({'numerator': 1, 'denominator': 1}, {'numerator': 1, 'denominator': 2}), 'COMMON_DAMAGE', 'Exact source half/full damage scale required')
        for row in value['reductions']:
            closed(row, {'child_action_id', 'definition_id', 'before', 'after', 'roll_ref'})
            need(uint(row['before']) and uint(row['after']), 'COMMON_DAMAGE', 'Exact integer reduction amounts required')
        fields = {'type', 'ordinal'}
        if value['packet_binding'].get('type') == 'region_trigger': fields |= {'trigger_id', 'region_id', 'trigger_kind', 'boundary_event_id', 'scene_revision'}
        closed(value['packet_binding'], fields)
    elif kind == 'CommonRuleEffect':
        closed(value['expiry'], {'kind', 'actor_id', 'boundary', 'remaining_count'})
        need(value['expiry']['kind'] in ('clock', 'turn_boundary', 'permanent', 'until_long_rest')
             and uint(value['expiry']['remaining_count']), 'COMMON_EFFECT', 'Closed effect expiry required')
        need(value['status'] in ('active', 'ended') and value['condition'] in (None, 'frightened_frozen', 'mockery_disadvantage', 'faerie_fire', 'paralyzed', 'incapacitated', 'prone', 'hidden','surprised','charmed','unconscious'),
             'COMMON_EFFECT', 'Only installed source effect conditions required')
    elif kind == "CommonActionReceipt":
        document(value["intent"], "CommonActionIntent"); document(value["budget_quote"], "CommonBudgetQuote")
        bp(value["event_range"], "EventRange")
        for row in value["executed_phases"]: closed(row, {"phase", "event_id"})
        for row in value["paid_costs"]: bp(row, "PaidCost")
        for row in value["roll_refs"]: closed(row, {"roll_ref", "action_id", "method", "phase", "result_fingerprint", "event_id"})
        for row in value["continuation_stack"]: document(row, "CommonContinuationFrame")
        ids(value["pending_window_ids"])
        if value["spatial_plan"] is not None: document(value["spatial_plan"], "CommonSpatialPlan")
        if value["outcome"] is not None: closed(value["outcome"], {"status", "reason_rule_id", "final_event_id"})
    elif kind == "CommonTurnState":
        for row in value["participants"]: closed(row, {"entity_id", "initiative_roll_ref", "initiative_total", "controller", "faction_id"})
        for group in value["shared_groups"]: closed(group, {"group_id", "member_ids"}); ids(group["member_ids"])
        for b in value["budgets"]: bp(b, "TurnBudget")
        bp(value["round_read_gate"], "RoundReadGate")
    elif kind == "CommonClockState":
        for row in value["slices"]: closed(row, {"round", "delta_ms", "event_id"})
    elif kind == "CommonPublicView":
        for feature in value['known_features']:
            closed(feature, {'feature_id', 'definition_id', 'name', 'available', 'status', 'activation', 'reason'})
            need(type(feature['available']) is bool and feature['status'] in ('available', 'pending', 'partial')
                 and feature['activation'] in ('trigger_only', 'own_turn', 'budget', 'passive'), 'COMMON_PUBLIC', 'Exact source feature execution status required')
        for participant in value["participants"]:
            closed(participant, {"entity_id", "controller", "faction_id", "initiative_total", "name", "hp", "max_hp", "temp_hp", "ac", "conditions", "attacks_per_action", "down"})
            need(all(type(participant[k]) is int for k in ("initiative_total", "hp", "max_hp", "temp_hp", "ac", "attacks_per_action"))
                 and type(participant["down"]) is bool, "COMMON_PUBLIC", "Exact public participant facts required")
        closed(value["spatial"], {"profile_id", "revision", "relations", "regions"})
        public_regions(value['spatial']['regions'])
        for relation in value["spatial"]["relations"]: closed(relation, {"entity_ids", "minimum_u", "maximum_u"}); ids(relation["entity_ids"])
        closed(value["own_body"], {"hp", "max_hp", "temp_hp", "conditions"} | (set(value['own_body']) & {'selected_abilities'}))
        need(all(uint(value["own_body"][k]) for k in ("hp", "max_hp", "temp_hp")), "COMMON_PUBLIC", "Exact own visible body required")
        bp(value["read_gate"], "RoundReadGate")
        if value["map_display"] is not None:
            display=value['map_display'];base={'profile_id','title','layers','surface_labels','current_layer_id'}
            closed(display,base|({'public_options'} if 'public_options' in display else
                {'obstacle_states','obstacle_labels','object_labels','region_labels','connections','interactions'}))
            need(display['profile_id']=='layered_2d.v1' and type(display['title']) is str
                and type(display['current_layer_id']) is str and type(display['layers']) is list,
                'COMMON_PUBLIC','Actual layered map display required')
            for layer in display['layers']:
                closed(layer, {'layer_id', 'label', 'surface_ids', 'obstacle_ids', 'region_ids'})
                need(type(layer['layer_id']) is type(layer['label']) is str,'COMMON_PUBLIC','Actual public layer labels required')
                for field in ('surface_ids','obstacle_ids','region_ids'):ids(layer[field])
            for field in ('surface_labels','obstacle_labels','object_labels','region_labels'):
                if field in display:need(type(display[field]) is dict and all(type(k) is type(v) is str for k,v in display[field].items()),
                    'COMMON_PUBLIC','Only actual public map labels required')
            if 'public_options' in display:need(type(display['public_options']) is list,'COMMON_PUBLIC','Original public options list required')
            else:
                need(type(display['obstacle_states']) is dict and all(type(k) is type(v) is str for k,v in display['obstacle_states'].items()),
                    'COMMON_PUBLIC','Actual public door states required')
                for group in ('connections','interactions'):
                    need(type(display[group]) is list,'COMMON_PUBLIC','Actual public map options required')
                    for row in display[group]:
                        if group=='connections':
                            closed(row,{'connection_id','label','entry_position','to_layer_id','to_layer_label','movement_cost_u','available','unavailable_reason'})
                            ids([row['connection_id']]);bp(row['entry_position'],'Position')
                            need(uint(row['movement_cost_u']) and type(row['to_layer_id']) is type(row['to_layer_label']) is str,
                                'COMMON_PUBLIC','Actual stair destination and source fee required')
                        else:
                            closed(row,{'interaction_id','label','position','available','unavailable_reason'})
                            ids([row['interaction_id']]);bp(row['position'],'Position')
                        need(type(row['label']) is str and type(row['available']) is bool and
                            (row['unavailable_reason'] is None or type(row['unavailable_reason']) is str),
                            'COMMON_PUBLIC','Actual public availability and reason required')
        for row in value["mechanical_log"]: closed(row, {"public_id", "seq", "payload"})
        for pending in value["pending_options"]:
            closed(pending, {"window_id", "root_action_id", "phase", "trigger_subject_id", "trigger_subject_name", "expected_revision", "decline_response_id", "options"})
            for option in pending["options"]: closed(option, {"option_id", "definition_id", "name", "operation", "summary", "response_id", "uses_reaction_resource", "costs"})
    elif kind == "CommonActionPreview":
        document(value["identity"], "CommonSpatialIdentity")
        if value["budget_quote"] is not None: document(value["budget_quote"], "CommonBudgetQuote")
        if value["spatial_plan"] is not None: document(value["spatial_plan"], "CommonPublicSpatialPlan")
        closed(value["side_effects"], {"dice_rolled", "resources_spent", "state_writes"})
        need(all(type(v) is int and v == 0 for v in value["side_effects"].values()), "COMMON_PUBLIC", "Preview must report exact zero side effects")
    elif kind == "CommonEventTransaction":
        for event in value["events"]: document(event, "CommonCombatEvent")
        if value["receipt_after"] is not None: document(value["receipt_after"], "CommonActionReceipt")
    elif kind == "CommonNarrativeSpatialFacts":
        for entity in value["entities"]: closed(entity, {"entity_id", "name"})
        for relation in value["relations"]: closed(relation, {"entity_ids", "minimum_u", "maximum_u"}); ids(relation["entity_ids"])
        need(value["units_per_ft"] == 1000, "COMMON_PUBLIC", "Exact shared spatial unit required")
        public_regions(value['regions'])


def public_regions(rows):
    for value in rows:
        if value.get('shape') == 'image_proxy':
            closed(value, {'effect_id', 'name', 'shape', 'solid', 'disbelieved', 'remaining_ms', 'investigable'})
            need(value['solid'] is False and type(value['disbelieved']) is type(value['investigable']) is bool and uint(value['remaining_ms']),
                 'COMMON_PUBLIC', 'Exact observed non-solid image facts required')
        else:
            closed(value, {'region_id', 'name', 'shape', 'dimensions', 'known_covered_entity_ids'})
            need(value['shape'] == 'circle', 'COMMON_PUBLIC', 'Only the currently installed fixed Cloud region is projected')
            ids(value['known_covered_entity_ids'])


def resolution(value):
    closed(value, {'roll_ids', 'packets', 'packet_index', 'attack_result', 'attack_selection', 'check_adjustment', 'reduction',
                   'extra_damage', 'extra_roll_refs', 'critical', 'save_success', 'opened_triggers'} | (set(value) & {'pending_save', 'settled_end_effects'}))
    if 'pending_save' in value:
        closed(value['pending_save'], {'target_id', 'roll_ref', 'ability', 'dc'})
        need(value['pending_save']['ability'] in ('str','dex','con','int','wis','cha','death') and uint(value['pending_save']['dc']),
             'COMMON_CONTINUATION', 'Saved numerical source save required')
    if 'settled_end_effects' in value: ids(value['settled_end_effects'])
    need(type(value['roll_ids']) is dict and all(type(x) is str for x in value['roll_ids'].values())
         and all(uint(value[k]) for k in ('packet_index', 'check_adjustment', 'reduction', 'extra_damage'))
         and value['attack_selection'] in ('single', 'higher', 'lower') and type(value['critical']) is bool
         and (value['save_success'] is None or type(value['save_success']) is bool), 'COMMON_CONTINUATION', 'Exact saved resolution fields required')
    ids(value['extra_roll_refs']); ids(value['opened_triggers'])
    for packet in value['packets']: document(packet, 'CommonDamagePacket')
