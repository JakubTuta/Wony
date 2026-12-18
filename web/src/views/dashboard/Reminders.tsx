import { useEffect, useState } from 'react';
import { fetchPanel } from '../../api';
import type { RemindersPanel } from '../../api';
import { useWony } from '../../lib/wonyContext';
import { CARD, SectionLabel } from '../../components/ui';

const QUICK_TIMER_MINUTES = [5, 10, 15, 30];

const POLL_MS = 15000;

function countdown(iso: string | null): string {
  if (!iso) return 'repeating';
  const seconds = Math.round((new Date(iso).getTime() - Date.now()) / 1000);
  if (seconds <= 0) return 'due now';
  if (seconds < 60) return `in ${seconds}s`;
  const minutes = Math.floor(seconds / 60);
  if (minutes < 60) return `in ${minutes}m`;
  const hours = Math.floor(minutes / 60);
  if (hours < 24) return `in ${hours}h`;
  return new Date(iso).toLocaleString([], { weekday: 'short', hour: '2-digit', minute: '2-digit' });
}

export function Reminders() {
  const { jobRanAt, runJob } = useWony();
  const [reminders, setReminders] = useState<RemindersPanel | null>(null);

  useEffect(() => {
    const load = () => fetchPanel<RemindersPanel>('reminders').then((r) => setReminders(r.data));
    load();
    const poll = setInterval(load, POLL_MS);
    return () => clearInterval(poll);
  }, [jobRanAt]);

  const items = reminders?.reminders ?? [];

  return (
    <div className={`${CARD} p-4.5 flex flex-col gap-3`}>
      <SectionLabel>Timers &amp; reminders</SectionLabel>
      <div className="flex gap-1.5 flex-wrap">
        {QUICK_TIMER_MINUTES.map((n) => (
          <button
            key={n}
            onClick={() => runJob('add_reminder', { when: `in ${n} minutes`, text: `${n} minute timer` }, { from: 'Dashboard' })}
            className="border-0 bg-teal-soft text-teal rounded-[9px] px-3 py-1.5 text-[13px] font-semibold"
          >
            {n} min
          </button>
        ))}
      </div>
      {items.length === 0 ? (
        <span className="text-sm text-muted">Nothing scheduled.</span>
      ) : (
        items.slice(0, 3).map((r) => (
          <div key={r.id} className="flex justify-between gap-2.5 items-baseline">
            <div className="flex flex-col gap-px min-w-0">
              <span className="text-[15px] font-medium truncate">
                {r.text || (r.action_job ? `Run ${r.action_job.replace(/_/g, ' ')}` : 'Timer')}
              </span>
              <span className="text-xs text-muted truncate">{r.when_str}</span>
            </div>
            <div className="flex items-baseline gap-1.5">
              <span className="font-mono text-xs text-red whitespace-nowrap">{countdown(r.next_run)}</span>
              <button
                onClick={() => runJob('manage_reminders', { action: 'cancel', id_or_text: r.id }, { from: 'Dashboard' })}
                aria-label={`Cancel ${r.text || 'timer'}`}
                className="border-0 bg-transparent text-muted text-base leading-none px-1"
              >
                ×
              </button>
            </div>
          </div>
        ))
      )}
    </div>
  );
}
