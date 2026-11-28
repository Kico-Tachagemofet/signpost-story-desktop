"""Code-native vectors from the exact selected DTO, no stretched private raster."""
import html
import json
from service.combat_space.geometry import height


def _ring(values):return ' '.join(f'{p["x_u"]},{p["y_u"]}' for p in values)
def _path(surface):
    return ' '.join('M'+' L'.join(f'{p["x_u"]} {p["y_u"]}' for p in ring)+' Z' for ring in [surface['polygon'],*surface['holes']])


def svg(projection,*,layer=None,path=None,rays=(),area=None):
    world=projection['world'];surfaces=[s for s in world['geometry']['surfaces'] if (layer is None or s['layer_id']==layer) and '.ceiling.' not in s['surface_id']]
    points=[p for s in surfaces for p in s['polygon']]
    if not points:return '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 800 400"><text x="40" y="80">此观察者尚无该层资料</text></svg>'
    xmin=min(p['x_u'] for p in points);xmax=max(p['x_u'] for p in points);ymin=min(p['y_u'] for p in points);ymax=max(p['y_u'] for p in points)
    margin=max(3000,(xmax-xmin)/30,(ymax-ymin)/30);view=(xmin-margin,ymin-margin,xmax-xmin+2*margin,ymax-ymin+2*margin)
    font=max(850,min(6500,view[2]/65));stroke=max(75,view[2]/750)
    out=[f'<svg xmlns="http://www.w3.org/2000/svg" role="img" aria-label="{html.escape(projection["title"])}真实空间" viewBox="'+ ' '.join(map(str,view))+'">',
        '<style>.floor{stroke:#9cbdc5;stroke-width:90;fill:#243c45;fill-rule:evenodd}.water{fill:#123e67}.climb{fill:#514a36}.wall{fill:#a4a0a0;stroke:#c8c3bd;stroke-width:35}.unit{fill:#76deaa;stroke:#d8fff2;stroke-width:70}.route{fill:none;stroke:#7effc6;stroke-width:210;stroke-linejoin:round}.ray{stroke:#ffb36b;stroke-width:160}.area{fill:#e9b743;fill-opacity:.2;stroke:#e9b743;stroke-width:90}text{fill:#d8e8eb;font:900px sans-serif;paint-order:stroke;stroke:#14232c;stroke-width:95;stroke-linejoin:round}</style>']
    out.append(f'<style>.floor{{stroke-width:{stroke}}}text{{font-size:{font}px;stroke-width:{font/10}}}</style>')
    for s in surfaces:
        if not s['traversal_modes'] and 'ceiling.' in s['surface_id']:continue
        cls='floor water' if s['traversal_modes']==['swim'] else 'floor climb' if s['traversal_modes']==['climb'] else 'floor'
        out.append(f'<path class="{cls}" d="{_path(s)}"/>')
    zs=[height(s['height_plane'],p['x_u'],p['y_u']) for s in surfaces for p in s['polygon']];zmin,zmax=min(zs),max(zs)
    from service.combat_space.geometry import polygon
    import shapely as sh
    visible=sh.union_all([polygon(s['polygon'],s['holes']) for s in surfaces])
    open_ids={d['obstacle_id'] for d in world['doors'] if d['state']=='open'}
    for o in world['geometry']['obstacles']:
        if o['obstacle_id'] in open_ids or o['z_max_u']<=zmin or o['z_min_u']>=zmax+8000:continue
        if not polygon(o['polygon']).intersects(visible):continue
        out.append(f'<polygon class="wall" points="{_ring(o["polygon"])}"/>')
    if area:
        from service.combat_space.geometry import area_shape
        a,_,_=area_shape(area)
        if a.geom_type=='Polygon':out.append('<polygon class="area" points="'+' '.join(f'{x},{y}' for x,y in a.exterior.coords)+'"/>')
    if path:
        for s in path['segments']:
            if layer and s['start']['layer_id']!=layer and s['end']['layer_id']!=layer:continue
            a,b=s['start'],s['end'];out.append(f'<path class="route" d="M{a["x_u"]} {a["y_u"]} L{b["x_u"]} {b["y_u"]}"/>')
    for a,b in rays:out.append(f'<path class="ray" d="M{a["x_u"]} {a["y_u"]} L{b["x_u"]} {b["y_u"]}"/>')
    for e in world['entities']:
        p=e['position']
        if layer is not None and p['layer_id']!=layer:continue
        out.append(f'<circle class="unit" cx="{p["x_u"]}" cy="{p["y_u"]}" r="{e["footprint"]["radius_u"]}"/>')
    groups={}
    for s in surfaces:
        label=projection['surface_labels'].get(s['surface_id']);key=(label,s['layer_id'])
        if label:groups.setdefault(key,[]).append(polygon(s['polygon'],s['holes']))
    for (label,_),values in groups.items():
        p=sh.union_all(values).representative_point()
        out.append(f'<text x="{p.x}" y="{p.y}" text-anchor="middle">{html.escape(label)}</text>')
    target=view[2]/6000;scale=next((n for n in (5,10,20,50,100,200,500) if n>=target),500)*1000
    sx,sy=xmin,ymax+margin*.65
    out.append(f'<path d="M{sx} {sy} h{scale}" stroke="#b5d2d8" stroke-width="{stroke}"/><text x="{sx+scale/2}" y="{sy-font*.3}" text-anchor="middle">{scale/1000:g} ft</text>')
    out.append('</svg>');return '\n'.join(out)


def player_html(projection):
    # Only this selected stored snapshot is embedded. No CSS-hidden authority,
    # unknown-layer menu, author notes, source image or private error detail.
    layers=sorted({s['layer_id'] for s in projection['world']['geometry']['surfaces'] if not s['layer_id'].startswith('ceiling.')})
    pages=''.join(f'<section><h2>{html.escape(layer)}</h2>{svg(projection,layer=layer)}</section>' for layer in layers)
    return '<!doctype html><html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width"><title>玩家已知空间</title><style>body{background:#101b25;color:#e1edf0;font:16px system-ui;margin:0;padding:24px}main{max-width:1200px;margin:auto}h1{font-size:24px}p{color:#a7bbc4}section{border:1px solid #3b5362;border-radius:16px;padding:16px;margin:20px 0}svg{width:100%;max-height:75vh}h2{font-size:16px}</style><main><h1>'+html.escape(projection['title'])+'</h1><p>仅含此观察者已知资料 · 空间候选，未接正式应用</p>'+pages+'</main></html>'
