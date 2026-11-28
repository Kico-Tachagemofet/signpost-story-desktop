// Minimal effect-aware harness for exercising actual component event handlers.
function depsChanged(old, deps) {
  return !old || !deps || !old.deps || deps.length !== old.deps.length
    || deps.some((value, i) => !Object.is(value, old.deps[i]));
}

function componentRunner() {
  const instances = new Map();
  let active = null, dirty = true, effects = [], component, props, tree;
  const cleanupInstance = state => { for (const cell of state.cells) cell?.cleanup?.(); };
  const runner = {
    useState(initial) {
      const state = active, index = state.cursor++;
      if (!state.cells[index]) state.cells[index] = { value: typeof initial === 'function' ? initial() : initial };
      return [state.cells[index].value, value => {
        state.cells[index].value = typeof value === 'function' ? value(state.cells[index].value) : value;
        dirty = true;
      }];
    },
    useRef(initial) {
      const state = active, index = state.cursor++;
      state.cells[index] ||= { current: initial };
      return state.cells[index];
    },
    useMemo(factory, deps) {
      const state = active, index = state.cursor++, old = state.cells[index];
      if (depsChanged(old, deps)) state.cells[index] = { deps, value: factory() };
      return state.cells[index].value;
    },
    useCallback(callback, deps) {
      return runner.useMemo(() => callback, deps);
    },
    useEffect(callback, deps) {
      const state = active, index = state.cursor++, old = state.cells[index];
      if (depsChanged(old, deps)) {
        old?.cleanup?.();
        const cell = { deps };
        state.cells[index] = cell;
        effects.push(() => { cell.cleanup = callback(); });
      }
    },
    React: {
      Fragment: Symbol('fragment'),
      createElement: (type, attrs, ...children) => ({ type, props: attrs || {}, children: children.flat(Infinity) }),
    },
    async mount(fn, initial) { component = fn; props = initial; dirty = true; return this.update(); },
    async update(next) {
      if (next) { props = next; dirty = true; }
      const renderFn = (fn, callProps, key) => {
        let state = instances.get(key);
        if (!state || state.type !== fn) {
          if (state) cleanupInstance(state);
          state = { type: fn, cells: [], cursor: 0 };
          instances.set(key, state);
        }
        state.cursor = 0;
        const previous = active;
        active = state;
        try { return fn(callProps); } finally { active = previous; }
      };
      const expandList = (items, prefix, seen) => {
        const out = [];
        const flat = Array.isArray(items) ? items.flat(Infinity) : [items];
        for (let i = 0; i < flat.length; i++) {
          const item = flat[i];
          if (item == null || typeof item === 'boolean') continue;
          if (typeof item !== 'object') { out.push(item); continue; }
          const itemKey = `${prefix}/${item.props?.key ?? i}`;
          if (item.type === runner.React.Fragment) {
            out.push(...expandList(item.children || [], itemKey, seen));
          } else {
            out.push(expandNode(item, itemKey, seen));
          }
        }
        return out;
      };
      const expandNode = (node, path, seen) => {
        if (!node || typeof node !== 'object') return node;
        if (node.type === runner.React.Fragment) {
          return { ...node, children: expandList(node.children || [], path, seen) };
        }
        if (typeof node.type === 'function') {
          seen.add(path);
          const childProp = node.props?.children !== undefined ? node.props.children
            : node.children?.length === 1 ? node.children[0]
            : node.children?.length ? node.children : undefined;
          const callProps = childProp !== undefined ? { ...node.props, children: childProp } : { ...node.props };
          const rendered = renderFn(node.type, callProps, path);
          const children = rendered == null
            ? (node.children?.length ? expandList(node.children, `${path}:jsx`, seen) : [])
            : expandList([rendered], path, seen);
          return { type: node.type, props: node.props, children };
        }
        return { ...node, children: expandList(node.children || [], path, seen) };
      };
      for (let attempt = 0; attempt < 40; attempt++) {
        if (dirty) {
          dirty = false;
          effects = [];
          const seen = new Set(['root']);
          const raw = renderFn(component, props || {}, 'root');
          tree = expandNode(raw, 'root/0', seen);
          for (const [key, state] of instances) {
            if (!seen.has(key)) { cleanupInstance(state); instances.delete(key); }
          }
          effects.forEach(effect => effect());
        }
        await new Promise(resolve => setImmediate(resolve));
        if (!dirty) return tree;
      }
      throw new Error('component did not settle');
    },
    unmount() {
      for (const state of instances.values()) cleanupInstance(state);
      instances.clear();
    },
  };
  return runner;
}
function element(tree, predicate) {
  if (!tree || typeof tree !== 'object') return null;
  if (predicate(tree)) return tree;
  for (const child of tree.children || []) { const found = element(child, predicate); if (found) return found; }
  return null;
}
module.exports = { componentRunner, element };
