"""Finite source path embedding for the adopted deck, rope and nest supports."""
from math import isqrt
from .contracts import need


def point(offset,segments):
    if not segments:return offset,0,'floor'
    rows=[row for row in segments if row['minimum_u']<=offset<=row['maximum_u']]
    need(rows,'SUPPORT_SOURCE','The actual route prefix needs a declared support or connector')
    row=next((row for row in rows if row['axis']=='horizontal'),rows[-1]);delta=offset-row['start_u']
    return (row['x_u']+(delta if row['axis']=='horizontal' else 0),row['z_u']+(delta if row['axis']=='vertical' else 0),row['id'])


def center_distance(first,second,segments):
    ax,az,_=point(first,segments);bx,bz,_=point(second,segments);square=(ax-bx)**2+(az-bz)**2
    value=isqrt(square);return value+(value*value<square)


def on_rigging(state,actor_id):
    route=state['spatial']['authority'].get('route',{})
    if actor_id not in route.get('offsets_u',{}):return False
    _,_,support=point(route['offsets_u'][actor_id],route.get('source_geometry',[]))
    return support=='rigging'


def require_supported_targets(state,target_ids,operation):
    if operation not in ('attack','opportunity','offhand','dissonant_whispers','cloud_daggers','vicious_mockery','hideous_laughter','hold_person','sleep','harpy_song'):return
    need(not any(on_rigging(state,aid) for aid in target_ids),'CLIMB_HAZARD_UNSUPPORTED',
         'This actual rigging damage or disabling intent needs an uninstalled fall continuation')


def cost(start,end,scene,actor,pack):
    from .world_passives import normal_climb
    segments=scene.get('supports',[]);terrain=scene.get('terrain_multiplier',1)
    if not segments:return abs(end-start)*terrain
    total=0
    for row in segments:
        distance=max(0,min(max(start,end),row['maximum_u'])-max(min(start,end),row['minimum_u']))
        multiplier=terrain+(1 if row['axis']=='vertical' and not normal_climb(actor,pack) else 0)
        total+=distance*multiplier
    return total


def validate(scene,actor_ids):
    from .contracts import closed
    closed(scene,{'scene_key','light','sunlight','anchors','unrecognized_actor_ids','terrain_multiplier','supports'}
        |(set(scene)&{'obscurity_zones','contact_source'}),'WORLD_SCENE_SOURCE')
    need(scene['light'] in ('bright','dim','dark') and type(scene['sunlight']) is bool
         and scene['terrain_multiplier'] in (1,2) and type(scene['anchors']) is dict
         and type(scene['unrecognized_actor_ids']) is list and set(scene['unrecognized_actor_ids'])<=set(actor_ids),
        'WORLD_SCENE_SOURCE','Actual finite scene light, ground and observer source required')
    for row in scene['supports']:
        closed(row,{'id','minimum_u','maximum_u','start_u','x_u','z_u','axis'},'SUPPORT_SOURCE')
        need(row['axis'] in ('horizontal','vertical') and all(type(row[k]) is int for k in ('minimum_u','maximum_u','start_u','x_u','z_u'))
             and row['minimum_u']<row['maximum_u'],'SUPPORT_SOURCE','Bounded finite source support required')
    for aid,anchor in scene['anchors'].items():
        need(anchor['anchor_id']==aid and type(anchor['offset_u']) is int and anchor['mode'] in ('walk','climb'),
            'WORLD_ANCHOR','Actual immutable known source anchor required')
