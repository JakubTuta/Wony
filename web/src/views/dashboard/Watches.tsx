import { useState } from 'react';
import { fetchPanel } from '../../api';
import type { WatchesPanel } from '../../api';
import { useWony } from '../../lib/wonyContext';
import { usePolling } from '../../lib/usePolling';
import { CARD, SectionLabel } from '../../components/ui';

const POLL_MS = 30000;

/** What the user asked to be told about. Nothing to show, no card. */
export function Watches() {
  const { jobRanAt, runJob } = useWony();
  const [panel, setPanel] = useState<WatchesPanel | null>(null);

  usePolling(
    () => fetchPanel<WatchesPanel>('watches').then((r) => setPanel(r.data)),
    POLL_MS,
    jobRanAt,
  );

  const items = panel?.watches ?? [];
  if (items.length === 0) return null;

  return (
    <div className={`${CARD} p-4.5 flex flex-col gap-3`}>
      <SectionLabel>Watching for</SectionLabel>
      {items.map((w) => (
        <div key={w.id} className="flex justify-between gap-2.5 items-baseline">
          <span className="text-[15px] font-medium min-w-0 break-words">{w.text}</span>
          <button
            onClick={() => runJob('watch_for', { action: 'remove', id_or_text: w.id }, { from: 'Dashboard' })}
            aria-label={`Stop watching: ${w.text}`}
            className="border-0 bg-transparent text-muted text-base leading-none px-1"
          >
            ×
          </button>
        </div>
      ))}
    </div>
  );
}
