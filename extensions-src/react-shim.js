const React = globalThis.__storyExtensionRuntime?.React;
if (!React) throw new Error('拓展界面尚未连接宿主 React runtime。');
export default React;
export const { Children, Component, Fragment, PureComponent, StrictMode, Suspense, cloneElement,
  createContext, createElement, createRef, forwardRef, isValidElement, lazy, memo, startTransition,
  use, useActionState, useCallback, useContext, useDebugValue, useDeferredValue, useEffect,
  useEffectEvent, useId, useImperativeHandle, useInsertionEffect, useLayoutEffect, useMemo,
  useOptimistic, useReducer, useRef, useState, useSyncExternalStore, useTransition, version } = React;

// Both JSX transforms stay on the host instance, including a bundler choosing
// the automatic runtime. No react/jsx-runtime implementation enters the bundle.
export function jsx(type, props, key) {
  return React.createElement(type, key === undefined ? props : { ...props, key });
}
export { jsx as jsxs, jsx as jsxDEV };
