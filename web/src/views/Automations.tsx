import { useCallback, useState } from 'react';
import { fetchAutomations, runAutomation, switchAutomation, type Automation } from '../api';
import { useWony } from '../lib/wonyContext';
import { usePolling } from '../lib/usePolling';
import { Button, CARD, SectionLabel, Switch } from '../components/ui';

function lastRun(automation: Automation): string {
  if (!automation.last_run) return 'Has not run yet';
  const at = new Date(automation.last_run);
  const when = at.toLocaleString([], { day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit' });
  return `Ran ${when}${automation.last_result ? ` · ${automation.last_result}` : ''}`;
}

/** Things Wony does on its own when something happens. Made by asking in the chat. */
export function Automations() {
  const { runJob } = useWony();
  const [found, setFound] = useState<Automation[] | null>(null);
  const [read, setRead] = useState(0);
  const [said, setSaid] = useState<Record<string, string>>({});
  const reload = useCallback(() => setRead((n) => n + 1), []);
  usePolling(() => fetchAutomations().then((list) => list && setFound(list)), 10000, read);

  const run = (id: string) => {
    setSaid((old) => ({ ...old, [id]: 'Running…' }));
    runAutomation(id).then((message) => {
      setSaid((old) => ({ ...old, [id]: message }));
      reload();
    });
  };

  return (
    <div className="px-8 pb-10 flex flex-col gap-3">
      <SectionLabel>Automations</SectionLabel>
      {found?.length === 0 && (
        <span className="text-sm text-muted">
          None yet. Ask in the chat, e.g. “when the washer is done after 22:00, turn off the kitchen light”.
        </span>
      )}
      <div className="grid gap-3 items-start" style={{ gridTemplateColumns: 'repeat(auto-fill, minmax(300px, 1fr))' }}>
        {found?.map((automation) => (
          <div key={automation.id} className={`${CARD} p-4.5 flex flex-col gap-2.5`}>
            <div className="flex justify-between items-start gap-3">
              <span className="text-base font-bold break-words min-w-0">When {automation.when}</span>
              <Switch
                checked={automation.enabled}
                label={`Automation: when ${automation.when}`}
                onChange={() => switchAutomation(automation.id, !automation.enabled).then(reload)}
              />
            </div>
            <span className="text-sm text-body2 break-words">{automation.does}</span>
            <span className="font-mono text-xs text-muted break-words">{said[automation.id] ?? lastRun(automation)}</span>
            <div className="flex gap-2 mt-1">
              <Button onClick={() => run(automation.id)}>Run now</Button>
              <button
                onClick={() =>
                  runJob(
                    'automation',
                    { action: 'remove', id_or_text: automation.id },
                    { from: 'Routines', title: 'Delete this automation?' },
                  ).then(reload)
                }
                className="border-0 bg-transparent text-red rounded-[9px] px-2.5 py-2 text-sm font-semibold ml-auto"
              >
                Delete
              </button>
            </div>
          </div>
        ))}
      </div>
    </div>
  );
}
