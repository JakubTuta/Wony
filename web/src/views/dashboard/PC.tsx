import { useCallback, useEffect, useState } from 'react';
import { fetchPanel } from '../../api';
import type { PcPanel } from '../../api';
import { useWony } from '../../lib/wonyContext';
import { CARD, SectionLabel, Switch } from '../../components/ui';

const POLL_MS = 30 * 1000;

function LevelSlider({ label, value, onCommit }: { label: string; value: number; onCommit: (level: number) => void }) {
  // The thumb follows the finger; the job runs once, on release.
  const [drag, setDrag] = useState<number | null>(null);
  const shown = drag ?? value;
  const commit = () => {
    if (drag === null) return;
    onCommit(drag);
    setDrag(null);
  };

  return (
    <label className="flex items-center gap-3">
      <span className="text-sm w-20 shrink-0">{label}</span>
      <input
        type="range"
        min={0}
        max={100}
        value={shown}
        aria-label={label}
        onChange={(e) => setDrag(Number(e.target.value))}
        onPointerUp={commit}
        onKeyUp={commit}
        className="flex-1 min-w-0 accent-accent"
      />
      <span className="font-mono text-[13px] w-8 text-right">{shown}</span>
    </label>
  );
}

function SwitchRow({ label, checked, onChange }: { label: string; checked: boolean; onChange: (next: boolean) => void }) {
  return (
    <div className="flex items-center justify-between gap-3">
      <span className="text-sm">{label}</span>
      <Switch checked={checked} onChange={() => onChange(!checked)} label={label} />
    </div>
  );
}

export function PC() {
  const { runJob, jobRanAt } = useWony();
  const [pc, setPc] = useState<PcPanel | null>(null);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(() => {
    fetchPanel<PcPanel>('pc').then((r) => {
      setPc(r.data);
      setError(r.error ?? r.data?.error ?? null);
    });
  }, []);

  useEffect(() => {
    load();
    const poll = setInterval(load, POLL_MS);
    return () => clearInterval(poll);
  }, [load, jobRanAt]);

  // Shown at once, then read back: the machine has the last word.
  const act = (args: Record<string, unknown>, patch: Partial<PcPanel>) => {
    setPc((prev) => (prev ? { ...prev, ...patch } : prev));
    runJob('pc_control', args, { from: 'Dashboard' }).finally(load);
  };

  const onOff = (next: boolean) => (next ? 'on' : 'off');

  return (
    <div className={`${CARD} p-4.5 flex flex-col gap-3.5`}>
      <SectionLabel>This PC</SectionLabel>
      {error || !pc ? (
        <span className="text-sm text-muted">{error ?? 'Reading this PC…'}</span>
      ) : (
        <>
          <LevelSlider
            label="Volume"
            value={pc.volume ?? 0}
            onCommit={(level) => act({ action: 'volume', value: String(level) }, { volume: level, muted: false })}
          />
          <SwitchRow
            label="Mute"
            checked={Boolean(pc.muted)}
            onChange={(next) => act({ action: 'mute', value: onOff(next) }, { muted: next })}
          />
          <SwitchRow
            label="Focus (hide notification pop-ups)"
            checked={Boolean(pc.focus)}
            onChange={(next) => act({ action: 'focus', value: onOff(next) }, { focus: next })}
          />
          {typeof pc.brightness === 'number' && (
            <LevelSlider
              label="Brightness"
              value={pc.brightness}
              onCommit={(level) => act({ action: 'brightness', value: String(level) }, { brightness: level })}
            />
          )}
        </>
      )}
    </div>
  );
}
