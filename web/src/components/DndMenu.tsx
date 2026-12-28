import { useEffect, useRef, useState } from 'react';
import { Moon } from 'lucide-react';
import { changeDnd, fetchDnd, type DoNotDisturb } from '../api';
import { usePolling } from '../lib/usePolling';
import { Switch } from './ui';

function why(dnd: DoNotDisturb): string {
  if (!dnd.active) return 'Alerts, reminders and timers reach you as they happen.';
  if (!dnd.meeting) return 'Alerts, reminders and timers wait until you switch this off.';
  const { title, until } = dnd.meeting;
  return until ? `On for “${title}” until ${until}.` : `On for ${title}.`;
}

export function DndMenu() {
  const [dnd, setDnd] = useState<DoNotDisturb | null>(null);
  const [open, setOpen] = useState(false);
  const ref = useRef<HTMLDivElement>(null);

  // A meeting turns it on and off by itself, so it is read now and then.
  usePolling(() => fetchDnd().then((found) => found && setDnd(found)), open ? 3000 : 10000, `${open}`);

  useEffect(() => {
    if (!open) return;
    function onClick(e: MouseEvent) {
      if (ref.current && !ref.current.contains(e.target as Node)) setOpen(false);
    }
    document.addEventListener('mousedown', onClick);
    return () => document.removeEventListener('mousedown', onClick);
  }, [open]);

  if (!dnd) return null;

  const change = (next: { on?: boolean; during_meetings?: boolean }) =>
    changeDnd(next).then((found) => found && setDnd(found));

  return (
    <div ref={ref}>
      <button
        onClick={() => setOpen((v) => !v)}
        className="h-10 min-w-10 shrink-0 rounded-full border-0 flex items-center justify-center gap-1.5 px-3 text-xs font-semibold whitespace-nowrap"
        style={{
          background: dnd.active ? 'var(--color-accent)' : open ? 'var(--color-pink-soft)' : 'var(--color-pink-faint)',
          color: dnd.active ? 'var(--color-on-accent)' : '#9E3A34',
        }}
        aria-label="Do not disturb"
        title="Do not disturb"
      >
        <Moon size={18} strokeWidth={2} />
        {dnd.active && <span>Do not disturb{dnd.waiting > 0 && ` · ${dnd.waiting}`}</span>}
      </button>
      {open && (
        <div
          className="absolute top-[52px] right-0 w-[340px] max-w-[calc(100vw-48px)] bg-surface border rounded-2xl flex flex-col gap-4 p-4.5"
          style={{ borderColor: 'var(--color-pink-border-2)', boxShadow: '0 18px 40px rgba(16,43,47,0.16)' }}
        >
          <div className="flex items-start gap-3">
            <div className="flex flex-col gap-0.5 flex-1 min-w-0">
              <span className="text-sm font-bold">Do not disturb</span>
              <span className="text-xs text-muted">{why(dnd)}</span>
            </div>
            <Switch checked={dnd.active} onChange={() => change({ on: !dnd.active })} label="Do not disturb" />
          </div>
          <div className="flex items-start gap-3">
            <div className="flex flex-col gap-0.5 flex-1 min-w-0">
              <span className="text-sm font-bold">On during meetings</span>
              <span className="text-xs text-muted">During calendar events with guests or a call link, or while Wony takes notes.</span>
            </div>
            <Switch
              checked={dnd.during_meetings}
              onChange={() => change({ during_meetings: !dnd.during_meetings })}
              label="On during meetings"
            />
          </div>
          {dnd.waiting > 0 && (
            <span className="text-xs text-muted">
              {dnd.waiting === 1 ? '1 message is waiting.' : `${dnd.waiting} messages are waiting.`}
            </span>
          )}
        </div>
      )}
    </div>
  );
}
