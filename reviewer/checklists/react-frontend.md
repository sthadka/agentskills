# React / Frontend Checklist Module

Apply when React imports or `.jsx`/`.tsx` UI components are present (adapt framework-specific hook checks for Vue/Svelte/Solid as needed). Supersedes overlapping `S2` XSS checks for DOM rendering.

| ID | Check | Default Severity |
|----|-------|-----------------|
| FE1 | Effect hygiene: `useEffect` dependency arrays are complete and accurate; avoid mirroring props/derived state via `useEffect` + `useState` when computed render values suffice | High |
| FE2 | Async & subscription cleanup: fetches, timers, event listeners, and observers cancel/clean up on unmount or dependency change (`AbortController` / ignored-flag) to prevent stale responses clobbering newer state | High |
| FE3 | Stale closure & ref safety: event handlers, keyboard shortcuts, and async callbacks read current state/refs rather than stale render closures | High |
| FE4 | XSS & DOM safety: no unsanitized `dangerouslySetInnerHTML`, unsafe `href="javascript:..."`, or unescaped user HTML injection | Critical |
| FE5 | List keys & rendering stability: stable domain IDs used as `key` (not array index on mutable/reorderable lists); no components defined inside render bodies | Medium |
| FE6 | State & component structure: components stay cohesive (avoid god components mixing data-fetching, business logic, and complex layout); avoid deep prop drilling (>2–3 levels) where composition/context fits | Medium |
| FE7 | Error boundaries & failure states: async views handle loading, empty, and error states gracefully; error boundaries prevent subtree crashes from blanking the app | Medium |
| FE8 | Accessibility & keyboard/overlay seams: semantic HTML, ARIA attributes, focus management, and keyboard shortcuts do not swallow parent handlers or misfire inside inputs/modals/popovers | Medium |
| FE9 | Bundle & asset hygiene: no heavy full-library imports for trivial utilities; code-splitting for large non-critical routes/charts | Low |
| FE10 | High-volume & overflow/layout resilience: non-scrolling sibling regions (headers, banners, dynamic lists) sharing a bounded flex/grid container with a scrollable or virtualized region are height-bounded so large item counts cannot collapse the primary scroll viewport (scroll container preserves `min-height: 0` and reachable overflow) | High |
