// T-057 K5-A: pure canvas projection helpers. World units are the server's
// 1/1000-foot coordinates. This module only converts coordinates and draws
// server-provided polygons/paths; it never measures rules or decides legality.

export function geometryBounds(geometry, observations = []) {
  const xs = [], ys = [];
  const collect = points => {
    for (const point of points || []) {
      if (Number.isFinite(point?.x_u) && Number.isFinite(point?.y_u)) { xs.push(point.x_u); ys.push(point.y_u); }
    }
  };
  for (const surface of geometry?.surfaces || []) collect(surface.polygon);
  for (const obstacle of geometry?.obstacles || []) collect(obstacle.polygon);
  for (const observation of observations) collect([observation.last_known_position]);
  if (!xs.length) return { minX: 0, minY: 0, maxX: 90000, maxY: 50000 };
  return { minX: Math.min(...xs), minY: Math.min(...ys), maxX: Math.max(...xs), maxY: Math.max(...ys) };
}

export function fitViewBox(bounds, aspect = 1.6, margin = 1.12) {
  const minWidth = 20000, minHeight = 12000;
  let width = Math.max((bounds.maxX - bounds.minX) * margin, minWidth);
  let height = Math.max((bounds.maxY - bounds.minY) * margin, minHeight);
  if (width / height < aspect) width = height * aspect;
  else height = width / aspect;
  const cx = (bounds.minX + bounds.maxX) / 2, cy = (bounds.minY + bounds.maxY) / 2;
  return { x: cx - width / 2, y: cy - height / 2, w: width, h: height };
}

export function worldToScreen(point, rect, box) {
  if (!rect?.width || !rect?.height || !box?.w || !box?.h) return { x: 0, y: 0 };
  return {
    x: rect.left + ((point.x_u - box.x) / box.w) * rect.width,
    y: rect.top + ((point.y_u - box.y) / box.h) * rect.height,
  };
}

export function screenToWorld(clientX, clientY, rect, box) {
  return {
    x_u: box.x + ((clientX - rect.left) / rect.width) * box.w,
    y_u: box.y + ((clientY - rect.top) / rect.height) * box.h,
  };
}

export function zoomViewBox(box, factor, anchor = null) {
  const nextW = Math.max(8000, Math.min(400000, box.w * factor));
  const nextH = Math.max(6000, Math.min(300000, box.h * factor));
  const ax = anchor?.x_u ?? (box.x + box.w / 2);
  const ay = anchor?.y_u ?? (box.y + box.h / 2);
  return {
    x: ax - ((ax - box.x) / box.w) * nextW,
    y: ay - ((ay - box.y) / box.h) * nextH,
    w: nextW, h: nextH,
  };
}

export function panViewBox(box, dxWorld, dyWorld) {
  return { ...box, x: box.x + dxWorld, y: box.y + dyWorld };
}

export function polygonPath(points) {
  if (!Array.isArray(points) || points.length < 3) return '';
  return points.map((point, index) => `${index === 0 ? 'M' : 'L'}${point.x_u},${point.y_u}`).join(' ') + ' Z';
}

export function surfacePath(surface) {
  const outer = polygonPath(surface?.polygon);
  if (!outer) return '';
  const holes = (surface?.holes || []).map(polygonPath).filter(Boolean).join(' ');
  return holes ? `${outer} ${holes}` : outer;
}

export function obstaclePath(obstacle) {
  return polygonPath(obstacle?.polygon);
}

export function pathPoints(path) {
  const points = [];
  for (const segment of path?.segments || []) {
    for (const point of [segment.start, segment.end]) {
      if (!Number.isFinite(point?.x_u) || !Number.isFinite(point?.y_u)) continue;
      const last = points.at(-1);
      if (!last || last.x_u !== point.x_u || last.y_u !== point.y_u) points.push({ x_u: point.x_u, y_u: point.y_u });
    }
  }
  return points;
}

export function pathPolyline(path) {
  const points = pathPoints(path);
  if (points.length < 2) return '';
  return points.map((point, index) => `${index === 0 ? 'M' : 'L'}${point.x_u},${point.y_u}`).join(' ');
}

export function visibleObservations(view) {
  const participants = new Map((view?.participants || []).map(item => [item.entity_id, item]));
  const observations = view?.knowledge?.entity_observations || [];
  return observations
    .filter(observation => observation.visibility === 'current' || observation.visibility === 'remembered')
    .filter(observation => participants.has(observation.entity_id))
    .map(observation => ({ ...observation, participant: participants.get(observation.entity_id) }));
}

// Layer membership is supplied by the observer projection. In particular,
// obstacle height ranges and surface planes are never used to invent it here.
export function displayLayers(view) {
  const layers = view?.map_display?.layers;
  if (!Array.isArray(layers)) return null;
  return layers.filter(layer => typeof layer?.layer_id === 'string'
    && Array.isArray(layer.surface_ids) && Array.isArray(layer.obstacle_ids) && Array.isArray(layer.region_ids));
}

export function selectedDisplayLayer(view, selectedId, layers = displayLayers(view)) {
  if (!layers) return null;
  const ownLayer = (view.knowledge?.entity_observations || [])
    .find(item => item.entity_id === view.observer_id)?.last_known_position?.layer_id;
  return layers.find(layer => layer.layer_id === selectedId)
    || layers.find(layer => layer.layer_id === ownLayer) || layers[0] || null;
}

export function layerGeometry(geometry, layer) {
  if (!layer) return geometry;
  const surfaces = new Set(layer.surface_ids), obstacles = new Set(layer.obstacle_ids);
  return { ...geometry,
    surfaces: (geometry?.surfaces || []).filter(surface => surfaces.has(surface.surface_id)),
    obstacles: (geometry?.obstacles || []).filter(obstacle => obstacles.has(obstacle.obstacle_id)),
  };
}

export function layerObservations(observations, layer) {
  return layer ? observations.filter(item => item.last_known_position?.layer_id === layer.layer_id) : observations;
}

export function knownRegions(view, layer = null) {
  const ids = layer ? new Set(layer.region_ids) : null;
  return (view?.knowledge?.region_observations || [])
    .filter(item => ['current', 'remembered'].includes(item.visibility))
    .filter(item => !ids || ids.has(item.region_id))
    .filter(item => item.last_known_state?.area);
}

// Display metadata is observer-scoped. Never derive names from mechanical ids.
// Older training labels occasionally included explicit author notes; keep those
// out of the player map until the host supplies a clean label.
export function safeMapLabel(value) {
  if (typeof value !== 'string') return null;
  const label = value.trim();
  return label && !/^(?:作者建议|作者备注|待确认|unconfirmed|proposed)[：:\s]/i.test(label) ? label : null;
}

export function ownLayerId(view) {
  return view?.map_display?.current_layer_id || (view?.knowledge?.entity_observations || [])
    .find(item => item.entity_id === view.observer_id)?.last_known_position?.layer_id || null;
}

export function regionDisplayGroups(regions, labels = {}) {
  const groups = new Map();
  for (const observation of regions) {
    const region = observation.last_known_state;
    const difficult = Number.isFinite(region.terrain_cost_numerator) && Number.isFinite(region.terrain_cost_denominator)
      && region.terrain_cost_denominator > 0 && region.terrain_cost_numerator > region.terrain_cost_denominator;
    const key = JSON.stringify([region.effect_instance_id || observation.region_id, observation.visibility,
      areaLayer(region.area), difficult]);
    if (!groups.has(key)) groups.set(key, { key, difficult, remembered: observation.visibility === 'remembered',
      label: safeMapLabel(labels[observation.region_id]) || (difficult ? '困难地形' : '已知区域'), areas: [] });
    groups.get(key).areas.push(region.area);
  }
  return [...groups.values()];
}

// Label layout only: these polygon checks never decide support, reachability,
// targets, movement cost or visibility. All inputs are already public geometry.
function insideRing(point, ring) {
  let inside = false;
  for (let i = 0, j = ring.length - 1; i < ring.length; j = i++) {
    const a = ring[i], b = ring[j];
    if ((a.y_u > point.y_u) !== (b.y_u > point.y_u)
      && point.x_u < (b.x_u - a.x_u) * (point.y_u - a.y_u) / (b.y_u - a.y_u) + a.x_u) inside = !inside;
  }
  return inside;
}

export function mapPlaceLabels(geometry, display, box, pixelWidth = 600, observations = []) {
  const scale = box.w / Math.max(1, pixelWidth), fontSize = 13 * scale;
  const occupied = observations.map(item => {
    const p = item.last_known_position, radius = Math.max(item.last_known_footprint?.radius_u || 1500, 18 * scale);
    return p ? { left: p.x_u - radius * 2, right: p.x_u + radius * 2, top: p.y_u - radius * 2, bottom: p.y_u + radius * 2 } : null;
  }).filter(Boolean);
  const overlap = (a, b) => a.left < b.right && a.right > b.left && a.top < b.bottom && a.bottom > b.top;
  const items = [...(geometry?.surfaces || []).map(item => ({ item, id: item.surface_id, label: display?.surface_labels?.[item.surface_id], kind: 'surface' })),
    ...(geometry?.obstacles || []).map(item => ({ item, id: item.obstacle_id, label: display?.obstacle_labels?.[item.obstacle_id], kind: 'obstacle' }))];
  const placed = [];
  for (const { item, id, kind, label: raw } of items) {
    const label = safeMapLabel(raw), ring = item.polygon;
    if (!label || !Array.isArray(ring) || ring.length < 3) continue;
    const xs = ring.map(p => p.x_u), ys = ring.map(p => p.y_u);
    const minX = Math.min(...xs), maxX = Math.max(...xs), minY = Math.min(...ys), maxY = Math.max(...ys);
    const labelWidth = [...label].reduce((sum, char) => sum + (/[^\x00-\x7f]/.test(char) ? 13 : 7), 0) * scale + 10 * scale;
    if (maxX - minX < labelWidth || maxY - minY < 19 * scale) continue;
    for (const [fx, fy] of [[.5, .5], [.5, .22], [.5, .78], [.25, .5], [.75, .5]]) {
      const point = { x_u: minX + (maxX - minX) * fx, y_u: minY + (maxY - minY) * fy };
      const rect = { left: point.x_u - labelWidth / 2, right: point.x_u + labelWidth / 2,
        top: point.y_u - 10 * scale, bottom: point.y_u + 10 * scale };
      if (rect.left < box.x || rect.right > box.x + box.w || rect.top < box.y || rect.bottom > box.y + box.h) continue;
      if (!insideRing(point, ring) || (item.holes || []).some(hole => insideRing(point, hole))) continue;
      if (occupied.some(other => overlap(rect, other))) continue;
      occupied.push(rect); placed.push({ id, kind, label, ...point, fontSize }); break;
    }
  }
  return placed;
}

export function areaLayer(area) {
  return area?.layer_id ?? area?.center?.layer_id ?? area?.origin?.layer_id ?? area?.start?.layer_id ?? null;
}

export function areaHeight(area) {
  if (!area) return null;
  const lower = area.shape === 'cube' ? area.origin?.z_u : area.z_min_u;
  const upper = area.shape === 'cube' ? lower + area.edge_u : area.z_max_u;
  return Number.isFinite(lower) && Number.isFinite(upper) ? { lower, upper } : null;
}

const validPoint = point => Number.isFinite(point?.x_u) && Number.isFinite(point?.y_u);
const positive = number => Number.isFinite(number) && number > 0;

// These are SVG projections of the supplied closed Area DTO, not a radius,
// range, coverage or floor-propagation calculation. Cube origin is its minimum
// corner; a line has flat caps; angles increase from +world-x toward +world-y.
export function areaDrawing(area) {
  if (!area) return null;
  if (area.shape === 'circle' && validPoint(area.center) && positive(area.radius_u)) {
    return { tag: 'circle', props: { cx: area.center.x_u, cy: area.center.y_u, r: area.radius_u } };
  }
  if (area.shape === 'cube' && validPoint(area.origin) && positive(area.edge_u)) {
    return { tag: 'rect', props: { x: area.origin.x_u, y: area.origin.y_u, width: area.edge_u, height: area.edge_u } };
  }
  if (area.shape === 'polygon' && Array.isArray(area.vertices) && area.vertices.length >= 3 && area.vertices.every(validPoint)) {
    return { tag: 'path', props: { d: polygonPath(area.vertices) } };
  }
  if (area.shape === 'line' && validPoint(area.start) && validPoint(area.end) && positive(area.width_u)) {
    const { start, end } = area;
    const dx = end.x_u - start.x_u, dy = end.y_u - start.y_u, length = Math.hypot(dx, dy);
    if (!length) return { tag: 'circle', props: { cx: start.x_u, cy: start.y_u, r: area.width_u / 2 } };
    const ox = -dy / length * area.width_u / 2, oy = dx / length * area.width_u / 2;
    return { tag: 'path', props: { d: polygonPath([
      { x_u: start.x_u + ox, y_u: start.y_u + oy }, { x_u: end.x_u + ox, y_u: end.y_u + oy },
      { x_u: end.x_u - ox, y_u: end.y_u - oy }, { x_u: start.x_u - ox, y_u: start.y_u - oy },
    ]) } };
  }
  if (area.shape === 'cone' && validPoint(area.origin) && positive(area.length_u)
    && Number.isFinite(area.direction_mdeg) && positive(area.angle_mdeg) && area.angle_mdeg <= 360000) {
    const { origin, length_u: radius } = area;
    if (area.angle_mdeg === 360000) return { tag: 'circle', props: { cx: origin.x_u, cy: origin.y_u, r: radius } };
    const radians = Math.PI / 180000;
    const start = (area.direction_mdeg - area.angle_mdeg / 2) * radians;
    const end = (area.direction_mdeg + area.angle_mdeg / 2) * radians;
    const a = { x_u: origin.x_u + radius * Math.cos(start), y_u: origin.y_u + radius * Math.sin(start) };
    const b = { x_u: origin.x_u + radius * Math.cos(end), y_u: origin.y_u + radius * Math.sin(end) };
    return { tag: 'path', props: { d: `M${origin.x_u},${origin.y_u} L${a.x_u},${a.y_u} A${radius},${radius} 0 ${area.angle_mdeg > 180000 ? 1 : 0} 1 ${b.x_u},${b.y_u} Z` } };
  }
  return null;
}

export function layerPath(path, layer = null) {
  const paths = [], transitions = [];
  for (const [index, segment] of (path?.segments || []).entries()) {
    const { start, end } = segment;
    if (!validPoint(start) || !validPoint(end)) continue;
    if (!layer || start.layer_id === layer.layer_id && end.layer_id === layer.layer_id) {
      paths.push({ key: index, d: `M${start.x_u},${start.y_u} L${end.x_u},${end.y_u}` });
    } else if (start.layer_id === layer.layer_id || end.layer_id === layer.layer_id) {
      const departure = start.layer_id === layer.layer_id;
      transitions.push({ key: index, point: departure ? start : end,
        otherLayerId: departure ? end.layer_id : start.layer_id, departure });
    }
  }
  const end = path?.segments?.at(-1)?.end;
  return { paths, transitions, end: validPoint(end) && (!layer || end.layer_id === layer.layer_id) ? end : null };
}
