import { useState } from 'react';
import { fetchPanel } from '../api';
import type { Fact, FactsPanel } from '../api';
import { useWony } from '../lib/wonyContext';
import { usePolling } from '../lib/usePolling';
import { CARD } from '../components/ui';

const POLL_MS = 30000;
const LINK = 'border-0 bg-transparent p-0 text-xs font-semibold';

export function Memory() {
  const { jobRanAt, runJob } = useWony();
  const [panel, setPanel] = useState<FactsPanel | null>(null);
  const [editing, setEditing] = useState<{ key: string; value: string } | null>(null);

  usePolling(
    () => fetchPanel<FactsPanel>('facts').then((r) => setPanel(r.data)),
    POLL_MS,
    jobRanAt,
  );

  const facts = panel?.facts ?? [];
  const guessed = facts.filter((f) => f.auto).length;

  const save = async () => {
    if (!editing?.value.trim()) return;
    const result = await runJob(
      'remember',
      { action: 'save', topic: editing.key, fact: editing.value.trim() },
      { from: 'About me' },
    );
    if (result.ok) setEditing(null);
  };

  const forget = (fact: Fact) =>
    runJob('remember', { action: 'forget', topic: fact.key }, { from: 'About me', title: `Forget “${fact.value}”?` });

  return (
    <div className="px-8 pb-10 flex flex-col gap-3 max-w-[760px]">
      {panel && (
        <span className="text-sm text-muted">
          {facts.length === 0
            ? 'Nothing yet. Say “remember that…” in the chat.'
            : guessed === 0
              ? 'All of these you asked Wony to remember.'
              : `${guessed} of ${facts.length} Wony worked out on its own. Saving one makes it yours.`}
        </span>
      )}
      {facts.map((fact) => (
        <div key={fact.key} className={`${CARD} px-4.5 py-3.5 flex flex-col gap-2`}>
          <div className="flex items-center gap-2.5 text-xs text-muted">
            <span className="font-semibold uppercase tracking-wide">{fact.key.replace(/_/g, ' ')}</span>
            {fact.auto && <span className="rounded-full bg-teal-soft text-teal px-2 py-0.5 font-semibold">worked out</span>}
            <span className="ml-auto font-mono">{fact.updated.slice(0, 10)}</span>
          </div>
          {editing?.key === fact.key ? (
            <form
              className="flex gap-2 items-center"
              onSubmit={(e) => {
                e.preventDefault();
                save();
              }}
            >
              <input
                autoFocus
                aria-label={fact.key.replace(/_/g, ' ')}
                value={editing.value}
                onChange={(e) => setEditing({ key: fact.key, value: e.target.value })}
                onKeyDown={(e) => e.key === 'Escape' && setEditing(null)}
                className="flex-1 min-w-0 border rounded-[9px] px-3 py-1.5 text-sm"
              />
              <button type="submit" className={`${LINK} text-red`}>Save</button>
              <button type="button" onClick={() => setEditing(null)} className={`${LINK} text-muted`}>Cancel</button>
            </form>
          ) : (
            <span className="text-[15px] break-words">{fact.value}</span>
          )}
          {editing?.key !== fact.key && (
            <div className="flex gap-3">
              <button onClick={() => setEditing({ key: fact.key, value: fact.value })} className={`${LINK} text-red`}>
                Correct
              </button>
              <button onClick={() => forget(fact)} className={`${LINK} text-muted`}>
                Forget
              </button>
            </div>
          )}
        </div>
      ))}
    </div>
  );
}
