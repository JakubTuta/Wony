import type { Job, Pin, PinKind, RoutineSummary } from '../../api';
import { WATCHER_NEEDS } from '../../lib/watchers';

interface Seed {
  id: string;
  job: string;
  kind: PinKind;
  title: string;
  args: Record<string, unknown>;
}

// One-tap actions and on/off switches. Anything with a live reading or a
// field to type in is a widget on the page instead (Now playing's volume,
// Timers, Shopping, To-do, This PC), so a job a widget covers is left out
// here — pinning it too would be a second copy of the same panel. Each entry
// only appears if this install registered the job (a module can be on in
// config and still lack its Python deps), and a watcher only if a module that
// can raise it is on. Looking at the screen is left out on purpose: from the
// dashboard it would only see the dashboard.
const SEEDS: Seed[] = [
  { id: 'meetings', job: 'manage_triggers', kind: 'toggle', title: 'Meeting reminders', args: { name: 'event_soon' } },
  { id: 'newmail', job: 'manage_triggers', kind: 'toggle', title: 'New mail', args: { name: 'new_email' } },
  { id: 'watchcal', job: 'manage_triggers', kind: 'toggle', title: 'New calendar events', args: { name: 'new_event' } },
  { id: 'free', job: 'check_free_time', kind: 'run', title: 'When am I free today', args: {} },
  { id: 'song', job: 'identify_song', kind: 'run', title: 'What song is playing', args: {} },
  { id: 'health', job: 'computer_health', kind: 'run', title: 'Computer health', args: {} },
  { id: 'undo', job: 'undo', kind: 'run', title: 'Undo last change', args: {} },
];

// A fresh dashboard gets this many routines; the rest are offered in "+ Add control".
const DEFAULT_ROUTINES = 2;

function routinePins(jobsByName: Map<string, Job>, routines: RoutineSummary[]): Pin[] {
  const job = jobsByName.get('routine');
  if (!job) return [];
  // The briefing is the one every install has, so it leads.
  const ordered = [...routines].sort((a, b) => Number(b.name === 'briefing') - Number(a.name === 'briefing'));
  return ordered.map((r) => ({
    id: `routine-${r.name}`,
    kind: 'run',
    job: 'routine',
    module: job.module,
    title: r.name.charAt(0).toUpperCase() + r.name.slice(1),
    args: { name: r.name },
  }));
}

/** Everything worth pinning that this install can run: its routines, then the
 * fixed suggestions. Feeds the first-run defaults and "+ Add control". */
export function suggestedPins(jobsByName: Map<string, Job>, routines: RoutineSummary[]): Pin[] {
  const modulesOn = new Set([...jobsByName.values()].map((j) => j.module));
  const fixed: Pin[] = [];
  for (const s of SEEDS) {
    const job = jobsByName.get(s.job);
    if (!job) continue;
    const needs = s.job === 'manage_triggers' ? WATCHER_NEEDS[String(s.args.name)] : [job.module];
    if (!needs.some((m) => modulesOn.has(m))) continue;
    fixed.push({ id: s.id, kind: s.kind, job: s.job, module: job.module, title: s.title, args: s.args });
  }
  return [...routinePins(jobsByName, routines), ...fixed];
}

export function defaultPins(jobsByName: Map<string, Job>, routines: RoutineSummary[]): Pin[] {
  const all = suggestedPins(jobsByName, routines);
  const routinesFirst = all.filter((p) => p.job === 'routine').slice(0, DEFAULT_ROUTINES);
  return [...routinesFirst, ...all.filter((p) => p.job !== 'routine')];
}

/** The same control: one job with the same arguments. */
export function samePin(a: Pin, b: Pin): boolean {
  return a.job === b.job && JSON.stringify(a.args) === JSON.stringify(b.args);
}

/** A toggle pin turns one watcher (helpers/automation/triggers.py) on or off; its live
 * state comes from health.triggers. */
export function isToggleOn(pin: Pin, triggers: Record<string, boolean> | undefined): boolean {
  return Boolean(triggers?.[String(pin.args.name ?? '')]);
}

/** The modules that must be on for a pin to mean anything. A watcher's job
 * lives in `status`, which is always on, but watching the inbox needs mail. */
export function pinModules(pin: Pin): string[] {
  if (pin.job === 'manage_triggers') return WATCHER_NEEDS[String(pin.args.name ?? '')] ?? [pin.module];
  return [pin.module];
}
