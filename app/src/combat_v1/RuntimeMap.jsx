import React, { useEffect, useMemo, useRef, useState } from 'react';
import { feet, labelFor, participantLabels, seatOf } from './runtime-format.js';
import {
  areaDrawing, areaHeight, areaLayer, displayLayers, fitViewBox, geometryBounds, knownRegions,
  layerGeometry, layerObservations, layerPath, mapPlaceLabels, obstaclePath, ownLayerId, panViewBox,
  regionDisplayGroups, safeMapLabel, screenToWorld, selectedDisplayLayer, surfacePath, visibleObservations, zoomViewBox,
} from './runtime-map.js';
import { displayVisual, visualLabel } from './runtime-visual.js';

// C6/C7 public canvas shared by legacy and common combat. Coordinate projection
// and display state stay here; paths, support, fees and legality stay on the host.
function AreaShape({ area, className, title, strokeWidth, layered2d, screenStroke = false }) {
  const drawing = areaDrawing(area);
  if (!drawing) return null;
  const Shape = drawing.tag;
  const height = layered2d ? null : areaHeight(area);
  return <Shape {...drawing.props} className={className} strokeWidth={strokeWidth} vectorEffect={screenStroke ? 'non-scaling-stroke' : undefined}
    style={screenStroke ? { strokeDasharray: '8 6' } : undefined} pointerEvents="none" data-area-shape={area.shape}>
    <title>{title}{height ? ` · 高度 ${feet(height.lower)}—${feet(height.upper)}` : ''}</title>
  </Shape>;
}

function ActionOverlay({ visual, path, layer, box, scale, layers }) {
  if (!visual) return null;
  const onLayer = point => point && (!layer || point.layer_id === layer.layer_id);
  const line = visual.line && onLayer(visual.line.origin) && onLayer(visual.line.target)
    && visual.line.origin.layer_id === visual.line.target.layer_id ? visual.line : null;
  const target = path.end || (onLayer(visual.target) ? visual.target : null);
  const blocker = onLayer(visual.blocker?.point) ? visual.blocker : null;
  const segments = path.paths.length ? path.paths.map(part => ({ ...part, start: visual.path.segments[part.key].start, end: visual.path.segments[part.key].end })) : line ? [{ key: 'intent', start: line.origin, end: line.target,
    d: `M${line.origin.x_u},${line.origin.y_u} L${line.target.x_u},${line.target.y_u}` }] : [];
  const labelAt = (point, offset) => ({ x: Math.max(box.x + 55 * scale, Math.min(box.x + box.w - 55 * scale, point.x_u)),
    y: Math.max(box.y + 28 * scale, Math.min(box.y + box.h - 18 * scale, point.y_u - offset * scale)) });
  const destinationLabel = target && labelAt(target, 48), blockerLabel = blocker && labelAt(blocker.point, -29);
  const label = visualLabel(visual);
  return <g className={`rc-action-overlay phase-${visual.phase}`} pointerEvents="none" data-visual-phase={visual.phase}
    data-preview-request-id={visual.request_id} aria-label={`地图动作标记 · ${label}`}>
    {segments.map(part => <g key={part.key}>
      <path d={part.d} className="rc-path-halo" fill="none" strokeWidth="6" vectorEffect="non-scaling-stroke" />
      <path d={part.d} className={`rc-preview-path ${line && !path.paths.length ? 'intent' : 'route'}`} fill="none"
        strokeWidth="2.5" strokeDasharray="8 6" vectorEffect="non-scaling-stroke" />
      {part.start && part.end && (part.start.x_u !== part.end.x_u || part.start.y_u !== part.end.y_u)
        && visual.line?.purpose !== 'teleport_destination' && <path className="rc-path-direction" fill="none" strokeWidth="2.5" vectorEffect="non-scaling-stroke"
          d={`M${-9 * scale},${-5 * scale} L0,0 L${-9 * scale},${5 * scale}`}
          transform={`translate(${part.end.x_u} ${part.end.y_u}) rotate(${Math.atan2(part.end.y_u - part.start.y_u, part.end.x_u - part.start.x_u) * 180 / Math.PI})`} />}
    </g>)}
    {path.transitions.map(part => <g key={part.key} className="rc-layer-transition">
      <circle cx={part.point.x_u} cy={part.point.y_u} r={10 * scale} fill="#f7e7c5" stroke="currentColor" strokeWidth="2" vectorEffect="non-scaling-stroke" />
      <text x={part.point.x_u} y={part.point.y_u} textAnchor="middle" dominantBaseline="central" fontSize={14 * scale} fill="currentColor">↕</text>
      <title>{part.departure ? '通往' : '来自'}{layers?.find(item => item.layer_id === part.otherLayerId)?.label || '另一层'}</title>
    </g>)}
    {target && <g className="rc-destination">
      <circle cx={target.x_u} cy={target.y_u} r={7 * scale} fill="#f6edda" fillOpacity=".85" stroke="currentColor" strokeWidth="2.5" vectorEffect="non-scaling-stroke" />
      <path d={`M${target.x_u},${target.y_u - 8 * scale} L${destinationLabel.x},${destinationLabel.y + 6 * scale}`}
        fill="none" stroke="currentColor" strokeWidth="1.5" vectorEffect="non-scaling-stroke" />
      <text x={destinationLabel.x} y={destinationLabel.y} fontSize={13 * scale} textAnchor="middle" className="rc-place-label" strokeWidth={4 * scale}>{label}</text>
    </g>}
    {blocker && <g className="rc-blocker" data-blocker-kind={blocker.kind} data-blocker-knowledge={blocker.knowledge}>
      <circle cx={blocker.point.x_u} cy={blocker.point.y_u} r={10 * scale} fill="#fff1dd" stroke="#a3372d" strokeWidth="2" vectorEffect="non-scaling-stroke" />
      <path d={`M${blocker.point.x_u - 5 * scale},${blocker.point.y_u - 5 * scale} l${10 * scale},${10 * scale} m${-10 * scale},0 l${10 * scale},${-10 * scale}`}
        stroke="#a3372d" strokeWidth="2.5" vectorEffect="non-scaling-stroke" />
      <text x={blockerLabel.x} y={blockerLabel.y} fontSize={12 * scale} textAnchor="middle" className="rc-place-label" strokeWidth={4 * scale}>已知阻挡 · {safeMapLabel(blocker.label) || '障碍'}</text>
      <title>{visual.explanation?.message || '按已知地图，这条效果线受到阻挡。'}</title>
    </g>}
  </g>;
}

export function RuntimeMap({ view, runtime, controller, mode, canMove = false, canAttack = false, canCast = false,
  chosenSpell = null, chosenSlot = null, selectedLayerId = null, onLayerChange, onCastPoint, onSelectTarget, targetId = null }) {
  const [boxState, setBoxState] = useState(null);
  const [mapWidth, setMapWidth] = useState(600);
  const mapRef = useRef(null), drag = useRef(null), suppressed = useRef(false);
  const layers = useMemo(() => displayLayers(view), [view]);
  const selectedLayer = selectedDisplayLayer(view, selectedLayerId, layers);
  const setLayerId = value => onLayerChange?.(value);
  const labels = useMemo(() => participantLabels(view), [view]);
  const geometry = useMemo(() => layers && !selectedLayer ? { surfaces: [], obstacles: [] }
    : layerGeometry(view.knowledge?.geometry_snapshot, selectedLayer), [view, layers, selectedLayer]);
  const observations = useMemo(() => layers && !selectedLayer ? []
    : layerObservations(visibleObservations(view), selectedLayer), [view, layers, selectedLayer]);
  const regions = useMemo(() => layers && !selectedLayer ? [] : knownRegions(view, selectedLayer), [view, layers, selectedLayer]);
  const regionGroups = useMemo(() => regionDisplayGroups(regions, view.map_display?.region_labels), [regions, view]);
  const drawOrder = useMemo(() => [...observations].sort((a, b) =>
    (a.entity_id === view.selected_actor_id ? 1 : 0) - (b.entity_id === view.selected_actor_id ? 1 : 0)), [observations, view.selected_actor_id]);
  const bounds = useMemo(() => geometryBounds(geometry, observations), [geometry, observations]);
  const box = boxState || fitViewBox(bounds, 1.6);
  const placeLabels = useMemo(() => mapPlaceLabels(geometry, view.map_display, box, mapWidth, observations), [geometry, view, box, mapWidth, observations]);
  const ownLayer = layers?.find(layer => layer.layer_id === ownLayerId(view));
  const layered2d = view.map_display?.profile_id === 'layered_2d.v1';
  const connections = (view.map_display?.connections || []).filter(item => item.entry_position?.layer_id === selectedLayer?.layer_id);
  const interactions = (view.map_display?.interactions || []).filter(item => item.position?.layer_id === selectedLayer?.layer_id);
  const hasOpenDoor = (geometry?.obstacles || []).some(item => view.map_display?.obstacle_states?.[item.obstacle_id] === 'open');
  const visual = displayVisual(runtime), previewPath = layerPath(visual?.path, selectedLayer), mapScale = box.w / mapWidth;
  const previewArea = visual?.area;
  const showPreviewArea = previewArea && (!layers || selectedLayer?.layer_id === areaLayer(previewArea));
  const aimable = (controller.canAim?.() ?? controller.canAct()) && !runtime.pending && !runtime.error && !runtime.submission;
  const geometryKey = JSON.stringify([view.combat_id, view.knowledge?.geometry_snapshot?.geometry_fingerprint,
    view.knowledge?.geometry_snapshot?.spatial_contract_version, layers]);

  useEffect(() => {
    const rect = mapRef.current?.getBoundingClientRect?.();
    setBoxState(fitViewBox(bounds, rect?.width && rect?.height ? rect.width / rect.height : 1.6));
  }, [geometryKey, selectedLayer?.layer_id]);

  useEffect(() => {
    const element = mapRef.current;
    if (!element || typeof ResizeObserver === 'undefined') return undefined;
    const observer = new ResizeObserver(entries => {
      const rect = entries[0]?.contentRect;
      if (!rect?.width || !rect?.height) return;
      setMapWidth(rect.width);
      setBoxState(previous => {
        if (!previous) return previous;
        const height = previous.w * rect.height / rect.width;
        return { ...previous, y: previous.y + (previous.h - height) / 2, h: height };
      });
    });
    observer.observe(element);
    return () => observer.disconnect();
  }, [view.combat_id]);

  const mapClick = event => {
    if (suppressed.current) { suppressed.current = false; return; }
    if (!mode || !aimable) return;
    const rect = event.currentTarget.getBoundingClientRect();
    const point = screenToWorld(event.clientX, event.clientY, rect, box);
    if (layers) {
      if (!selectedLayer) return;
      point.layer_id = selectedLayer.layer_id;
      const surfaceId = event.target.closest?.('[data-surface-id]')?.getAttribute('data-surface-id');
      if (selectedLayer.surface_ids.includes(surfaceId)) point.surface_id = surfaceId;
    }
    if (mode === 'move' && canMove) void controller.moveTo(point);
    if (mode === 'cast' && canCast) {
      if (onCastPoint) void onCastPoint(point);
      else if (chosenSlot && chosenSpell) void controller.castAt(chosenSpell.name, chosenSlot, point);
    }
  };
  const pointerDown = event => {
    if (event.button !== 0 || event.target.closest?.('.rc-token')) return;
    drag.current = { x: event.clientX, y: event.clientY, box: { ...box } };
    suppressed.current = false;
    event.currentTarget.setPointerCapture?.(event.pointerId);
  };
  const pointerMove = event => {
    if (!drag.current) return;
    const rect = event.currentTarget.getBoundingClientRect();
    const dx = (event.clientX - drag.current.x) / rect.width * drag.current.box.w;
    const dy = (event.clientY - drag.current.y) / rect.height * drag.current.box.h;
    if (Math.abs(event.clientX - drag.current.x) + Math.abs(event.clientY - drag.current.y) > 4) suppressed.current = true;
    setBoxState(panViewBox(drag.current.box, -dx, -dy));
  };
  const pointerUp = () => { drag.current = null; };

  return (
      <div className="rc-map-wrap">
        {layers && <div className="rc-map-layers" aria-label="地图楼层">
          <span className="rc-own-layer">你在 <strong>{ownLayer?.label || '已知位置待同步'}</strong></span>
          <label>查看 <select aria-label="选择地图楼层" value={selectedLayer?.layer_id || ''}
            disabled={!layers.length} onChange={event => {
              setLayerId(event.target.value);
            }}>
            {layers.map(layer => <option key={layer.layer_id} value={layer.layer_id}>{layer.label || layer.layer_id}</option>)}
            {!layers.length && <option value="">尚无已知楼层</option>}
          </select></label>
          {ownLayer && ownLayer.layer_id !== selectedLayer?.layer_id && <button type="button" className="rc-link" onClick={() => setLayerId(ownLayer.layer_id)}>回到所在层</button>}
        </div>}
        <svg ref={mapRef} className={`rc-map mode-${mode || 'none'}`} viewBox={`${box.x} ${box.y} ${box.w} ${box.h}`}
          preserveAspectRatio="none" role={onSelectTarget || mode === 'attack' ? 'group' : 'img'} aria-label="战斗地图"
          onWheel={event => {
            const rect = event.currentTarget.getBoundingClientRect();
            const anchor = screenToWorld(event.clientX, event.clientY, rect, box);
            setBoxState(zoomViewBox(box, event.deltaY > 0 ? 1.15 : 0.87, anchor));
          }}
          onPointerDown={pointerDown} onPointerMove={pointerMove} onPointerUp={pointerUp}
          onPointerCancel={pointerUp} onLostPointerCapture={pointerUp} onClick={mapClick}>
          <defs>
            <pattern id="rc-grid" width="10000" height="10000" patternUnits="userSpaceOnUse">
              <path d="M 10000 0 L 0 0 0 10000" fill="none" stroke="#8a794f" strokeOpacity="0.18" strokeWidth="120" />
            </pattern>
            <pattern id="rc-wall" width="2400" height="2400" patternUnits="userSpaceOnUse" patternTransform="rotate(45)">
              <line x1="0" y1="0" x2="0" y2="2400" stroke="#5b5546" strokeWidth="700" strokeOpacity="0.55" />
            </pattern>
            <pattern id="rc-difficult" width="3600" height="3600" patternUnits="userSpaceOnUse">
              <rect width="3600" height="3600" fill="#ad925c" fillOpacity="0.16" />
              <circle cx="900" cy="900" r="210" fill="#8b754b" fillOpacity="0.4" />
            </pattern>
          </defs>
          {(geometry?.surfaces || []).map(surface =>
            <path key={surface.surface_id} data-surface-id={surface.surface_id} d={surfacePath(surface)} fill="#d8c8a4" fillRule="evenodd" stroke="#9a865c" strokeWidth={Math.max(120, box.w / 1200)}>
              <title>{safeMapLabel(view.map_display?.surface_labels?.[surface.surface_id]) || '已知地面'}</title>
            </path>)}
          <rect x={box.x} y={box.y} width={box.w} height={box.h} fill="url(#rc-grid)" pointerEvents="none" />
          {regionGroups.map(group => <g key={group.key} className={group.difficult ? 'rc-terrain-group' : 'rc-region-group'} aria-label={group.label}>
            {group.areas.every(area => area.shape === 'polygon') && group.difficult
              ? <path d={group.areas.map(area => areaDrawing(area)?.props.d || '').join(' ')} className={`rc-difficult ${group.remembered ? 'remembered' : ''}`} pointerEvents="none" />
              : group.areas.map((area, index) => <AreaShape key={index} area={area}
                className={`rc-area known ${group.difficult ? 'rc-difficult' : ''} ${group.remembered ? 'remembered' : ''}`} title={group.label}
                strokeWidth={Math.max(100, box.w / 1300)} layered2d={layered2d} />)}
          </g>)}
          {(geometry?.obstacles || []).map(obstacle => {
            const doorState = view.map_display?.obstacle_states?.[obstacle.obstacle_id];
            const opened = doorState === 'open';
            return <path key={obstacle.obstacle_id} d={obstaclePath(obstacle)} data-obstacle-id={obstacle.obstacle_id} data-door-state={doorState}
              fill={opened ? 'none' : 'url(#rc-wall)'} stroke={opened ? '#789270' : '#4c4639'}
              strokeDasharray={opened ? `${box.w / 180} ${box.w / 260}` : undefined} strokeWidth={Math.max(100, box.w / 1600)}>
              <title>{safeMapLabel(view.map_display?.obstacle_labels?.[obstacle.obstacle_id]) || '障碍'}{opened ? ' · 已打开' : doorState === 'closed' ? ' · 已关闭' : doorState === 'locked' ? ' · 已上锁' : ''}</title>
            </path>;
          })}
          {placeLabels.map(label => <text key={label.id} x={label.x_u} y={label.y_u} fontSize={label.fontSize}
            textAnchor="middle" dominantBaseline="central" className="rc-place-label" pointerEvents="none"
            strokeWidth={4 * box.w / mapWidth}>{label.label}</text>)}
          {[...connections.map(item => ({ id: item.connection_id, label: item.label, point: item.entry_position, symbol: '↕' })),
            ...interactions.map(item => ({ id: item.interaction_id, label: item.label, point: item.position, symbol: '◆' }))].map(item => <g key={item.id} className="rc-map-entry" pointerEvents="none" data-entry-id={item.id}>
              <circle cx={item.point.x_u} cy={item.point.y_u} r={10 * box.w / mapWidth} fill="#e9e0c5" stroke="#615b3d" strokeWidth={box.w / mapWidth} />
              <text x={item.point.x_u} y={item.point.y_u} textAnchor="middle" dominantBaseline="central" fontSize={14 * box.w / mapWidth}>{item.symbol}</text>
              <text x={item.point.x_u} y={item.point.y_u + 24 * box.w / mapWidth} textAnchor="middle" className="rc-place-label" fontSize={12 * box.w / mapWidth} strokeWidth={4 * box.w / mapWidth}>{safeMapLabel(item.label) || '已知入口'}</text>
            </g>)}
          {showPreviewArea && <AreaShape area={previewArea} className="rc-area preview" title="范围预览" strokeWidth={2} screenStroke layered2d={layered2d} />}
          {drawOrder.map(observation => {
            const label = labelFor(labels, observation.entity_id);
            const seat = seatOf(observation.participant);
            const point = observation.last_known_position || { x_u: box.x, y_u: box.y };
            const radius = Math.max(observation.last_known_footprint?.radius_u || 1500, box.w / 140);
            const current = observation.entity_id === view.selected_actor_id;
            const remembered = observation.visibility === 'remembered';
            let labelX = seat === 'foe' ? point.x_u + radius * 2.1 : seat === 'other' ? point.x_u : point.x_u - radius * 2.1;
            let labelY = seat === 'ally' ? point.y_u + radius * 2.4 : seat === 'foe' ? point.y_u - radius * 1.5 : seat === 'player' ? point.y_u - radius * 1.5 : point.y_u - radius * 1.9;
            const anchor = seat === 'foe' ? 'start' : seat === 'other' ? 'middle' : 'end';
            const labelWidth = [...label].reduce((sum, char) => sum + (/[^\x00-\x7f]/.test(char) ? 14 : 8), 0) * mapScale;
            const leftInset = anchor === 'end' ? labelWidth : anchor === 'middle' ? labelWidth / 2 : 0;
            const rightInset = anchor === 'start' ? labelWidth : anchor === 'middle' ? labelWidth / 2 : 0;
            // Text layout is in screen pixels; physical body footprints remain
            // the exact observer projection even on a very small training map.
            labelX = Math.max(box.x + leftInset + 12 * mapScale, Math.min(box.x + box.w - rightInset - 12 * mapScale, labelX));
            labelY = Math.max(box.y + 26 * mapScale, Math.min(box.y + box.h - 12 * mapScale, labelY));
            const selectable = Boolean(onSelectTarget) && aimable && mode !== 'move' && mode !== 'cast';
            const activateTarget = event => {
              if (mode === 'attack' && canAttack) { event.stopPropagation(); void controller.attackTarget(observation.entity_id); }
              else if (selectable) { event.stopPropagation(); onSelectTarget(observation.entity_id); }
            };
            return <g key={observation.entity_id} className={`rc-token ${seat} ${current ? 'current' : ''} ${remembered ? 'remembered' : ''} ${targetId === observation.entity_id ? 'selected' : ''}`}
              role={selectable || mode === 'attack' && canAttack ? 'button' : undefined}
              tabIndex={selectable || mode === 'attack' && canAttack ? 0 : undefined}
              aria-label={selectable ? `选择目标：${label}` : mode === 'attack' && canAttack ? `攻击${label}` : undefined}
              onClick={activateTarget} onKeyDown={event => {
                if ((selectable || mode === 'attack' && canAttack) && ['Enter', ' '].includes(event.key)) { event.preventDefault(); activateTarget(event); }
              }}>
              {targetId === observation.entity_id && <circle cx={point.x_u} cy={point.y_u} r={radius + 5 * mapScale}
                className="rc-target-ring" fill="none" stroke="#514b7a" strokeWidth="2" vectorEffect="non-scaling-stroke" />}
              {current && <circle cx={point.x_u} cy={point.y_u} r={radius * 1.8} className="rc-current-ring" fill="none" stroke="#8a5a31" strokeWidth={Math.max(140, box.w / 700)} />}
              <circle cx={point.x_u} cy={point.y_u} r={radius} className="rc-token-body" strokeWidth={Math.max(120, box.w / 800)} />
              <text x={labelX} y={labelY} textAnchor={anchor} className="rc-token-label"
                fontSize={14 * mapScale} stroke="#f2e7cf" strokeWidth={4 * mapScale} paintOrder="stroke">{label}</text>
            </g>;
          })}
          <ActionOverlay visual={visual} path={previewPath} layer={selectedLayer} box={box} scale={mapScale} layers={layers} />
        </svg>
        <div className="rc-map-tools" aria-label="地图缩放">
          <button type="button" aria-label="放大" onClick={() => setBoxState(zoomViewBox(box, 0.8))}>＋</button>
          <button type="button" aria-label="缩小" onClick={() => setBoxState(zoomViewBox(box, 1.25))}>－</button>
          <button type="button" aria-label="复位地图" onClick={() => {
            const rect = mapRef.current?.getBoundingClientRect();
            setBoxState(fitViewBox(bounds, rect?.width && rect?.height ? rect.width / rect.height : 1.6));
          }}>复位</button>
        </div>
        <div className="rc-map-hint">
          {runtime.pending ? '正在结算这次操作，请稍候' : runtime.submission ? runtime.submission.waitingForView ? '同次结果已确认，正在更新画面' : '结果待确认，正在查询这一次操作'
            : runtime.previewPending ? '正在计算这次落点…'
              : visual?.phase === 'reaction' ? '这次动作正在等待反应'
              : visual?.phase === 'rejected' ? '不可执行 · 见右侧原因；可重选落点'
              : visual?.line?.purpose === 'teleport_destination' ? '虚线标出传送落点'
              : visual?.line ? '虚线为瞄准提示；范围以图中轮廓为准'
              : mode === 'attack' ? '选择攻击目标，先确认能否攻击'
                : mode === 'move' ? `移动模式 · 点击${selectedLayer?.label || '地面'}选择目的地`
                  : mode === 'cast' ? `施法模式 · 点击${selectedLayer?.label || '地面'}选择${chosenSpell?.name || '法术'}落点`
                    : mode === 'use_connection' ? '连接点预览 · 请核对目的楼层与费用'
                      : mode === 'interact' ? '机关预览 · 确认后执行'
                        : onSelectTarget ? '点击角色选择目标；选择移动或点地法术后点击地图' : '可缩放、拖动；选择动作后点地图'}
          {previewPath.transitions.length > 0 && ' · ↕ 标记为跨层连接'}
        </div>
        {previewArea && <div className="rc-map-area-note">{showPreviewArea ? '已显示服务端范围预览' : '范围位于另一楼层'}</div>}
        {(regionGroups.some(group => group.difficult) || hasOpenDoor) && <div className="rc-terrain-legend">
          {regionGroups.some(group => group.difficult) && <span>点纹：困难地形</span>}
          {hasOpenDoor && <span> 绿虚线：已打开的门</span>}
        </div>}
      </div>
  );
}
