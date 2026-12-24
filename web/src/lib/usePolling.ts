import { useEffect, useRef } from 'react';

/** Calls `load` now, then every `ms` while the page can be seen, and once more
 * when it comes back into view. A new `changed` value (a job ran) loads again.
 * A hidden tab asks for nothing. */
export function usePolling(load: () => unknown, ms: number, changed?: unknown): void {
  const latest = useRef(load);
  useEffect(() => {
    latest.current = load;
  });

  useEffect(() => {
    const whenSeen = () => {
      if (!document.hidden) latest.current();
    };
    latest.current();
    const timer = setInterval(whenSeen, ms);
    document.addEventListener('visibilitychange', whenSeen);
    return () => {
      clearInterval(timer);
      document.removeEventListener('visibilitychange', whenSeen);
    };
  }, [ms, changed]);
}
