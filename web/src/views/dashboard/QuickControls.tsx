import { useEffect, useState } from 'react';
import { Loader2, Search, X } from 'lucide-react';
import { fetchPanel } from '../../api';
import type { Pin, RoutinesPanel } from '../../api';
import { useWony } from '../../lib/wonyContext';
import { humanize, isWidgetCovered } from '../../lib/jobs';
import { anyModuleHealth, moduleMessage } from '../../lib/moduleHealth';
import { Modal, SectionLabel, Switch } from '../../components/ui';
import { isToggleOn, pinModules, samePin, suggestedPins } from './seed';

// These jobs only mean something with a specific argument, so each is offered
// through its own suggestions rather than as a bare command.
const NEEDS_ARGUMENTS = new Set(['routine', 'manage_triggers']);

export function QuickControls({ editing }: { editing: boolean }) {
  const { pins, setPins, health } = useWony();
  const [picker, setPicker] = useState(false);
  const [status, setStatus] = useState<Record<string, string>>({});

  if (pins === null) return null;

  const remove = (id: string) => setPins(pins.filter((p) => p.id !== id));
  const note = (id: string, text: string) => setStatus((prev) => ({ ...prev, [id]: text }));

  // A pin whose module is switched off stays saved, so it comes back with the
  // module; it only shows while editing, where it can still be removed.
  const shown = pins.filter(
    (pin) => editing || health === null || anyModuleHealth(pinModules(pin), health).state !== 'off',
  );

  return (
    <section className="flex flex-col gap-3">
      <div className="flex items-baseline justify-between">
        <SectionLabel>Quick controls</SectionLabel>
        {editing && <span className="text-[13px] text-red">Remove controls or add one from the list</span>}
      </div>
      <div className="grid gap-3" style={{ gridTemplateColumns: 'repeat(auto-fill, minmax(220px, 1fr))' }}>
        {shown.map((pin) => (
          <PinCard
            key={pin.id}
            pin={pin}
            editing={editing}
            status={status[pin.id]}
            onNote={(text) => note(pin.id, text)}
            onRemove={() => remove(pin.id)}
          />
        ))}
        {editing && (
          <button
            onClick={() => setPicker(true)}
            className="border-[1.5px] border-dashed rounded-[14px] min-h-[148px] text-teal text-[15px] font-semibold bg-transparent"
            style={{ borderColor: 'var(--color-dashed-border)' }}
          >
            + Add control
          </button>
        )}
      </div>
      {picker && (
        <ControlPicker
          existing={pins}
          onClose={() => setPicker(false)}
          onPick={(pin) => {
            setPicker(false);
            setPins([...pins, pin]);
          }}
        />
      )}
    </section>
  );
}

function PinCard({
  pin,
  editing,
  status,
  onNote,
  onRemove,
}: {
  pin: Pin;
  editing: boolean;
  status?: string;
  onNote: (text: string) => void;
  onRemove: () => void;
}) {
  const { jobsByName, health, settings, runJob, sendText } = useWony();
  const job = jobsByName.get(pin.job);
  const [toggledOn, setToggledOn] = useState<boolean | null>(null);
  const [switching, setSwitching] = useState(false);

  const isOn = toggledOn ?? isToggleOn(pin, health?.triggers);

  // Not broken until health says so; before it arrives every module reads "off".
  const { state, explain } = anyModuleHealth(pinModules(pin), health);
  const broken = health !== null && state !== 'ok';

  // Disabling the button is the whole guard: React flushes the re-render before
  // the next click, and the server runs jobs one at a time, so extra clicks
  // would just queue up as repeat runs.
  const [running, setRunning] = useState(false);

  const run = () => {
    // A routine only hands back its steps for the model to carry out, so it
    // reads properly as a chat answer rather than as the raw instructions.
    if (pin.job === 'routine' && pin.args.name) {
      sendText(`Run my ${String(pin.args.name)} routine`);
      onNote('Asked in the chat');
      return;
    }
    setRunning(true);
    onNote('Running…');
    runJob(pin.job, pin.args, { from: 'Dashboard' })
      .then((res) => {
        if (res.cancelled) onNote('Cancelled');
        else onNote(res.error ? `Failed: ${res.error}` : `Ran at ${new Date().toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' })}`);
      })
      .finally(() => setRunning(false));
  };

  return (
    <div className="relative h-full">
      <div
        className={`bg-surface border border-border rounded-[14px] p-4 flex flex-col gap-3 min-h-[148px] h-full ${broken ? 'opacity-55' : ''}`}
      >
        <div className="flex justify-between items-start gap-2">
          <div className="flex flex-col gap-0.5 min-w-0">
            <span className="text-[11px] text-muted">
              {settings?.modules.find((m) => m.key === pin.module)?.label ?? humanize(pin.module)}
            </span>
            <span className="text-base font-semibold">{pin.title}</span>
          </div>
          {pin.kind === 'toggle' && !broken && (
            <Switch
              checked={isOn}
              disabled={switching}
              label={pin.title}
              onChange={() => {
                // The switch moves only once the job has really run: a cancelled
                // confirm or a failure leaves it where the server still has it.
                const next = !isOn;
                setSwitching(true);
                runJob(pin.job, { ...pin.args, action: next ? 'on' : 'off' }, { from: 'Dashboard' })
                  .then((res) => {
                    if (res.ok && !res.error && !res.cancelled) setToggledOn(next);
                    else if (res.error) onNote(`Failed: ${res.error}`);
                  })
                  .catch(() => onNote('Failed: could not reach Wony'))
                  .finally(() => setSwitching(false));
              }}
            />
          )}
        </div>

        <span className="text-[13px] text-muted line-clamp-3">
          {broken ? moduleMessage(explain, health, settings?.modules, pin.module) : (status ?? job?.summary ?? '')}
        </span>

        {!broken && pin.kind === 'run' && (
          <div className="mt-auto flex gap-1.5 flex-wrap items-center">
            <button
              onClick={run}
              disabled={running}
              className="border-0 bg-accent text-on-accent rounded-[9px] px-3.5 py-2 text-sm font-semibold flex items-center gap-1.5 disabled:opacity-70"
            >
              {running && <Loader2 size={14} className="animate-spin" />}
              {running ? 'Running…' : 'Run'}
            </button>
          </div>
        )}
      </div>
      {editing && (
        <button
          onClick={onRemove}
          aria-label={`Remove ${pin.title}`}
          className="absolute -top-2 -right-2 w-6 h-6 rounded-full border-0 bg-accent text-on-accent font-bold leading-none"
        >
          ×
        </button>
      )}
    </div>
  );
}

function ControlPicker({
  existing,
  onClose,
  onPick,
}: {
  existing: Pin[];
  onClose: () => void;
  onPick: (pin: Pin) => void;
}) {
  const { jobs, jobsByName } = useWony();
  const [routines, setRoutines] = useState<RoutinesPanel['routines']>([]);
  const [q, setQ] = useState('');

  useEffect(() => {
    fetchPanel<RoutinesPanel>('routines').then((r) => setRoutines(r.data?.routines ?? []));
  }, []);

  const query = q.toLowerCase();
  const matches = (text: string) => !query || text.toLowerCase().includes(query);

  // What a removed control or a new routine comes back as: the same pin the
  // first-run defaults used, minus what is already on the page.
  const all = suggestedPins(jobsByName, routines);
  const suggested = all.filter((s) => !existing.some((p) => samePin(p, s)) && matches(`${s.title} ${s.job}`));

  const offered = new Set([...existing, ...all].map((p) => p.job));
  const commands = jobs.filter(
    (j) =>
      !offered.has(j.name) &&
      !NEEDS_ARGUMENTS.has(j.name) &&
      !isWidgetCovered(j.name) &&
      j.parameters.required.length === 0 &&
      (matches(j.name) || matches(j.summary)),
  );

  return (
    <Modal onClose={onClose}>
      <div className="flex justify-between items-center">
        <span className="text-lg font-bold">Add a control</span>
        <button onClick={onClose} aria-label="Close" className="border-0 bg-transparent text-sm text-muted font-semibold">
          <X size={16} />
        </button>
      </div>
      <div className="relative">
        <Search size={14} className="absolute left-2.5 top-1/2 -translate-y-1/2 text-muted" />
        <input
          autoFocus
          value={q}
          onChange={(e) => setQ(e.target.value)}
          placeholder="Search controls"
          className="w-full border rounded-[9px] pl-8 pr-2.5 py-2 text-sm"
          style={{ borderColor: 'var(--color-border)' }}
        />
      </div>
      <div className="overflow-auto max-h-[50vh] -mx-2">
        {suggested.length > 0 && <PickerHeading>Suggested</PickerHeading>}
        {suggested.map((pin) => (
          <PickerRow
            key={pin.id}
            title={pin.title}
            detail={pin.kind === 'toggle' ? 'On/off switch' : jobsByName.get(pin.job)?.summary ?? ''}
            module={pin.module}
            onClick={() => onPick(pin)}
          />
        ))}
        {commands.length > 0 && <PickerHeading>All commands</PickerHeading>}
        {commands.map((j) => (
          <PickerRow
            key={j.name}
            title={humanize(j.name)}
            detail={j.summary}
            module={j.module}
            onClick={() =>
              onPick({ id: `${j.name}-${Date.now()}`, kind: 'run', job: j.name, module: j.module, title: humanize(j.name), args: {} })
            }
          />
        ))}
        {suggested.length === 0 && commands.length === 0 && (
          <span className="block px-3 py-2.5 text-sm text-muted">Nothing left to add.</span>
        )}
      </div>
    </Modal>
  );
}

function PickerHeading({ children }: { children: string }) {
  return <div className="px-3 pt-2 pb-1 text-[11px] font-semibold uppercase tracking-[0.08em] text-muted">{children}</div>;
}

function PickerRow({ title, detail, module, onClick }: { title: string; detail: string; module: string; onClick: () => void }) {
  return (
    <button
      onClick={onClick}
      className="w-full flex justify-between gap-2.5 border-0 bg-transparent rounded-[9px] px-3 py-2.5 text-left hover:bg-page"
    >
      <div className="flex flex-col gap-0.5 min-w-0">
        <span className="text-[15px] font-medium">{title}</span>
        <span className="text-[13px] text-muted">{detail}</span>
      </div>
      <span className="font-mono text-[11px] text-muted shrink-0">{module}</span>
    </button>
  );
}
