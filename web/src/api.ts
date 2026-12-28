export interface JobParameter {
  type: string;
  description: string;
  items?: { type: string };
  enum?: (string | number | boolean)[];
}

export interface Job {
  name: string;
  module: string;
  summary: string;
  description: string;
  /** The job has a confirm gate (see helpers/confirm.py). */
  confirms: boolean;
  /** Which values of `args.action` ask first — null when every call does. */
  confirm_words: string[] | null;
  parameters: {
    properties: Record<string, JobParameter>;
    required: string[];
  };
}

export interface HealthModule {
  status: string;
  reason: string;
  hint: string;
}

export interface Compute {
  stt_device: 'GPU' | 'CPU' | string;
  tts_device: 'GPU' | 'CPU' | string;
  cuda_ok: boolean;
  hint: string;
}

export interface Diagnostic {
  type: 'diagnostic';
  level: 'info' | 'warning' | 'error';
  source: string;
  message: string;
  hint: string;
  ts: string;
}

export interface HealthResponse {
  provider: string;
  model: string | null;
  modules: Record<string, HealthModule>;
  compute?: Compute;
  diagnostics?: Diagnostic[];
  background: string[];
  /** Whether each watcher (helpers/triggers.py) is on, by trigger name. */
  triggers: Record<string, boolean>;
}

export interface JobsResponse {
  jobs: Job[];
}

export interface InvokeResponse {
  ok: boolean;
  result: string;
  error?: string;
}

/** A picture or document handed over with a message; `data` is base64. */
export interface ChatAttachment {
  name: string;
  mime: string;
  data: string;
}

export interface ChatCall {
  name: string;
  args: Record<string, unknown>;
  result: string;
  needs_confirm?: boolean;
}

export interface ChatResponse {
  id: number | null;
  text: string;
  calls: ChatCall[];
}

const BASE = '/api';

// ── Panels ─────────────────────────────────────────────────────────────────
// A panel is what a job would have said, handed over before it became a
// sentence. Reading one never involves the model.

export interface PanelInfo {
  key: string;
  label: string;
  module: string;
}

export interface WeatherPanel {
  city: string;
  description: string;
  temperature: number | null;
  feels_like: number | null;
  unit: string;
  humidity: number | null;
  wind: number | null;
  wind_unit: string;
  icon: string;
  condition: number;
  sunrise: number | null;
  sunset: number | null;
  error: string | null;
}

export interface ForecastDay {
  date: string;
  label: string;
  high: number;
  low: number;
  description: string;
}

export interface ForecastPanel {
  city: string;
  today: string;
  unit: string;
  days: ForecastDay[];
  error: string | null;
}

export interface AgendaEvent {
  id: string;
  title: string;
  start: string;
  end: string;
  all_day: boolean;
  location: string;
  account: string;
}

export interface AgendaPanel {
  events: AgendaEvent[];
  today: string;
  days: string[];
  timezone: string;
}

// One entity, already decided to be exactly one widget.
export interface Control {
  entity_id: string;
  name: string;
  domain: string;
  state: string;
  on: boolean;
  available: boolean;
  level: number | null;
  options: string[];
  press: boolean;
  number: boolean;
  toggle: boolean;
  slider: boolean;
  guarded: boolean;
  /** Setpoint and the room's own reading in degrees; null for anything that is not a thermostat. */
  target: number | null;
  current: number | null;
}

/** What a device reports rather than does: a battery level, a filter's life left. */
export interface Reading {
  name: string;
  value: string;
}

export interface Device {
  name: string;
  primary: Control;
  extras: Control[];
  readings: Reading[];
}

export interface DevicesPanel {
  areas: { name: string; devices: Device[] }[];
  locks_allowed: boolean;
}

export interface NowPlaying {
  active: boolean;
  is_playing?: boolean;
  title?: string;
  artist?: string;
  album?: string;
  art_url?: string | null;
  progress_ms?: number;
  duration_ms?: number;
  shuffle?: boolean;
  device?: string;
  volume?: number | null;
}

/** Spotify devices to play on; `selected` is where music goes now. */
export interface MusicDevices {
  devices: { name: string; selected: boolean }[];
}

export type Provider = 'google' | 'microsoft';

/** One sign-in per account covers every module of its provider. */
export interface Account {
  name: string;
  provider: Provider;
  email: string;
  /** The default account for its provider. */
  primary: boolean;
  signed_in: boolean;
  /** The provider signed Wony out, or a switch needs a new OK. */
  needs_sign_in: boolean;
  /** Which of the provider's modules the current sign-in covers. */
  modules: Record<string, boolean>;
}

export interface ProviderInfo {
  label: string;
  /** Which of the provider's modules are switched on. */
  modules: Record<string, boolean>;
  /** Empty when an account can be added; otherwise why not. */
  problem: string;
}

export interface AccountsPanel {
  accounts: Account[];
  providers: Record<Provider, ProviderInfo>;
}

export interface InboxMessage {
  id: string;
  sender: string;
  subject: string;
  snippet: string;
  date: string;
}

export interface InboxPanel {
  unread_total: number;
  messages: InboxMessage[];
  error: string | null;
}

/** A panel read that never throws — every caller wants to show the failure. */
export interface PanelResult<T> {
  data: T | null;
  error: string | null;
}

export async function fetchPanels(): Promise<PanelInfo[]> {
  const res = await fetch(`${BASE}/panels`);
  if (!res.ok) return [];
  const data = await res.json();
  return data.panels ?? [];
}

export async function fetchPanel<T>(key: string): Promise<PanelResult<T>> {
  try {
    const res = await fetch(`${BASE}/panel/${key}`);
    if (!res.ok) {
      const body = await res.json().catch(() => ({}));
      return { data: null, error: body.detail ?? `Could not load ${key}.` };
    }
    return { data: await res.json(), error: null };
  } catch {
    return { data: null, error: 'Wony is not responding.' };
  }
}

/** Moves music to the named Spotify device and remembers the choice. */
export async function chooseMusicDevice(name: string): Promise<{ ok: boolean; text: string }> {
  try {
    const res = await fetch(`${BASE}/music/device`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ name }),
    });
    const body = await res.json().catch(() => ({}));
    return res.ok
      ? { ok: true, text: body.text ?? '' }
      : { ok: false, text: body.detail ?? 'Could not change the device.' };
  } catch {
    return { ok: false, text: 'Wony is not responding.' };
  }
}

export async function controlDevice(
  entity_id: string,
  action: string,
  value?: number,
  option?: string,
): Promise<{ ok: boolean; text: string }> {
  try {
    const res = await fetch(`${BASE}/devices/control`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ entity_id, action, value, option }),
    });
    if (!res.ok) {
      const body = await res.json().catch(() => ({}));
      return { ok: false, text: body.detail ?? 'That did not work.' };
    }
    return res.json();
  } catch {
    return { ok: false, text: 'Wony is not responding.' };
  }
}

// ── Smart home map ─────────────────────────────────────────────────────────
// One floor plan, and where devices sit on it as fractions (0-1) of its size.

export interface MapPlacement {
  entity_id: string;
  x: number;
  y: number;
}

export interface DeviceMap {
  image: { url: string; width: number; height: number } | null;
  placements: MapPlacement[];
}

export type MapResult<T> = { ok: true; data: T } | { ok: false; text: string };

async function mapRequest<T>(path: string, init?: RequestInit): Promise<MapResult<T>> {
  try {
    const res = await fetch(`${BASE}/devices/map${path}`, init);
    const body = await res.json().catch(() => ({}));
    if (!res.ok) {
      return { ok: false, text: typeof body.detail === 'string' ? body.detail : 'That did not work.' };
    }
    return { ok: true, data: body };
  } catch {
    return { ok: false, text: 'Wony is not responding.' };
  }
}

export const fetchDeviceMap = () => mapRequest<DeviceMap>('');

/** The file's own bytes, as the speech endpoint takes audio. */
export const uploadMapImage = (file: File) =>
  mapRequest<DeviceMap>('/image', {
    method: 'PUT',
    headers: { 'Content-Type': file.type || 'application/octet-stream' },
    body: file,
  });

export const saveMapPlacements = (placements: MapPlacement[]) =>
  mapRequest<{ ok: boolean }>('/placements', {
    method: 'PUT',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ placements }),
  });

export const deleteDeviceMap = () => mapRequest<{ ok: boolean }>('', { method: 'DELETE' });

// ── Notifications ──────────────────────────────────────────────────────────

export interface Notification {
  id: number | null;
  ts: string;
  kind: 'info' | 'reminder' | 'alert' | 'error';
  source: string;
  text: string;
  acknowledged: boolean;
}

export async function fetchNotifications(): Promise<Notification[]> {
  try {
    const res = await fetch(`${BASE}/notifications`);
    if (!res.ok) return [];
    const data = await res.json();
    return data.notifications ?? [];
  } catch {
    return [];
  }
}

/** Omit the id to clear everything unread. */
export async function ackNotifications(id?: number): Promise<void> {
  const url = id === undefined ? `${BASE}/notifications/ack-all` : `${BASE}/notifications/${id}/ack`;
  await fetch(url, { method: 'POST' }).catch(() => {});
}

export type ErrandStatus = 'queued' | 'running' | 'waiting' | 'done' | 'failed' | 'stopped';

export interface Errand {
  id: number;
  goal: string;
  status: ErrandStatus;
  plan: string[];
  /** How many of the plan's steps are done. */
  step: number;
  result: string;
  /** Dollars, 0 for a model without a price. */
  cost: number;
  updated: string;
  questions: { id: number; text: string }[];
}

/** Null when the list could not be read. */
export async function fetchErrands(): Promise<Errand[] | null> {
  try {
    const res = await fetch(`${BASE}/errands`);
    if (!res.ok) return null;
    return (await res.json()).errands ?? [];
  } catch {
    return null;
  }
}

export async function stopErrand(id: number): Promise<void> {
  await fetch(`${BASE}/errands/${id}/stop`, { method: 'POST' }).catch(() => {});
}

export interface Automation {
  id: string;
  when: string;
  does: string;
  enabled: boolean;
  last_run: string;
  last_result: string;
}

/** Null when the list could not be read. */
export async function fetchAutomations(): Promise<Automation[] | null> {
  try {
    const res = await fetch(`${BASE}/automations`);
    if (!res.ok) return null;
    return (await res.json()).automations ?? [];
  } catch {
    return null;
  }
}

async function automationRequest(path: string, body?: unknown): Promise<string> {
  try {
    const res = await fetch(`${BASE}/automations/${path}`, {
      method: 'POST',
      headers: body ? { 'Content-Type': 'application/json' } : undefined,
      body: body ? JSON.stringify(body) : undefined,
    });
    return (await res.json()).message ?? '';
  } catch {
    return 'Wony did not answer.';
  }
}

export const switchAutomation = (id: string, enabled: boolean) => automationRequest(id, { enabled });

export const runAutomation = (id: string) => automationRequest(`${id}/run`);

export type MeetingStatus = 'recording' | 'writing' | 'done' | 'failed';

export interface Meeting {
  id: number;
  status: MeetingStatus;
  title: string;
  started: string;
  minutes: number;
  summary: string;
  decisions: string[];
  actions: string[];
  actions_added: boolean;
  error: string;
  /** Dollars, 0 for a model without a price. */
  cost: number;
}

export interface Meetings {
  recording: { id: number; seconds: number } | null;
  meetings: Meeting[];
}

/** Null when the list could not be read. */
export async function fetchMeetings(): Promise<Meetings | null> {
  try {
    const res = await fetch(`${BASE}/meetings`);
    return res.ok ? await res.json() : null;
  } catch {
    return null;
  }
}

export async function fetchTranscript(id: number): Promise<string> {
  try {
    const res = await fetch(`${BASE}/meetings/${id}`);
    return res.ok ? (await res.json()).transcript : '';
  } catch {
    return '';
  }
}

async function meetingRequest(path: string): Promise<string> {
  try {
    const res = await fetch(`${BASE}/meetings/${path}`, { method: 'POST' });
    const body = await res.json();
    return body.message ?? body.detail ?? '';
  } catch {
    return 'Wony did not answer.';
  }
}

export const startMeeting = () => meetingRequest('start');
export const stopMeeting = () => meetingRequest('stop');
export const addMeetingActions = (id: number) => meetingRequest(`${id}/actions`);
export const redoMeeting = (id: number) => meetingRequest(`${id}/redo`);

export interface DoNotDisturb {
  /** Alerts are waiting instead of reaching you, by the switch or by a meeting. */
  active: boolean;
  during_meetings: boolean;
  /** The meeting it is on for; `until` is "" while notes are being taken. */
  meeting: { title: string; until: string } | null;
  waiting: number;
}

async function dndRequest(change?: { on?: boolean; during_meetings?: boolean }): Promise<DoNotDisturb | null> {
  try {
    const res = await fetch(
      `${BASE}/dnd`,
      change && { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(change) },
    );
    return res.ok ? await res.json() : null;
  } catch {
    return null;
  }
}

export const fetchDnd = () => dndRequest();
export const changeDnd = (change: { on?: boolean; during_meetings?: boolean }) => dndRequest(change);

export async function answerErrand(approvalId: number, approve: boolean): Promise<void> {
  await fetch(`${BASE}/approvals/${approvalId}`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ approve }),
  }).catch(() => {});
}

export interface AppConfig {
  assistant: { name: string };
  /** False when the server was started on its own (no tray to relaunch it). */
  can_restart: boolean;
  voice: { stt: { silence_ms: number; max_seconds: number } };
}

export interface Capability {
  key: string;
  label: string;
  description: string;
  example: string;
}

export interface Capabilities {
  working: Capability[];
  available: Capability[];
}

// ── Settings ───────────────────────────────────────────────────────────────
// Everything a user may change without opening config.yaml. The server owns
// the list; the UI only renders what it is given.

export interface SettingField {
  key: string;
  label: string;
  kind: 'text' | 'longtext' | 'number' | 'toggle' | 'choice' | 'secret';
  help: string;
  choices: string[];
  /** Display text for a choice whose raw value (a voice name like "af_heart")
   * means nothing on its own. Choices absent here just show their own value. */
  choice_labels: Record<string, string>;
  /** A page that helps pick a value, such as one where the voices can be heard. */
  link: { text: string; url: string } | null;
  min: number | null;
  max: number | null;
  step: number | null;
  restart: boolean;
  /** Which modules this field applies to (any one switched on shows it), or
   * none for a global setting. Module-scoped fields render on that module's
   * page instead of Settings. */
  modules: string[];
  /** For kind 'secret': true/false means whether it's set in .env — the
   * actual value is never sent to the browser. A typed string is a new
   * value waiting to be saved. */
  value: string | number | boolean | null;
}

export interface SettingsModule {
  key: string;
  label: string;
  help: string;
  example: string;
  enabled: boolean;
  always_on: boolean;
}

export interface SettingsResponse {
  sections: { title: string; fields: SettingField[] }[];
  modules: SettingsModule[];
  config_file: string;
  /** What the AI has been asked this month, as a sentence. */
  usage: string;
}

export interface SettingsSaveResult {
  written: string[];
  restart_required: boolean;
}

export async function fetchSettings(): Promise<SettingsResponse> {
  const res = await fetch(`${BASE}/settings`);
  if (!res.ok) throw new Error(`Could not load settings: ${res.status}`);
  return res.json();
}

export async function saveSettings(
  updates: Record<string, unknown>,
  modules?: string[],
): Promise<SettingsSaveResult> {
  const res = await fetch(`${BASE}/settings`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ updates, modules: modules ?? null }),
  });
  if (!res.ok) {
    const body = await res.json().catch(() => ({}));
    throw new Error(body.detail ?? 'Could not save settings.');
  }
  return res.json();
}

export interface Reminder {
  id: string;
  text: string;
  action_job: string;
  action_args: Record<string, unknown>;
  when_str: string;
  repeating: boolean;
  next_run: string | null;
}

/** Something Wony remembers about the user; `auto` if it worked it out itself. */
export interface Fact {
  key: string;
  value: string;
  auto: boolean;
  updated: string;
}

export interface FactsPanel {
  facts: Fact[];
}

export interface WatchesPanel {
  watches: { id: string; text: string }[];
}

export interface RemindersPanel {
  reminders: Reminder[];
}

export interface NoteList {
  name: string;
  count: number;
  items: string[];
}

export interface NotesPanel {
  lists: NoteList[];
}

/** The This PC panel. `brightness` is null where Windows cannot dim the screen. */
export interface PcPanel {
  volume?: number;
  muted?: boolean;
  focus?: boolean;
  brightness?: number | null;
  error: string | null;
}

export interface TaskRow {
  title: string;
  /** A day, "2026-12-24", or null. */
  due: string | null;
  list: string;
  /** Which to-do module holds it: `tasks` (Google) or `todo` (Microsoft). */
  module: string;
  account: string;
}

export interface TasksPanel {
  tasks: TaskRow[];
  total: number;
  error: string | null;
}

export interface RoutineSummary {
  name: string;
  steps: string;
}

export interface RoutinesPanel {
  routines: RoutineSummary[];
}

export async function fetchConfig(): Promise<AppConfig> {
  const res = await fetch(`${BASE}/config`);
  if (!res.ok) throw new Error(`Config fetch failed: ${res.status}`);
  return res.json();
}

export async function restartApp(): Promise<void> {
  const res = await fetch(`${BASE}/restart`, { method: 'POST' });
  if (!res.ok) {
    const data = await res.json().catch(() => ({}));
    throw new Error(typeof data.detail === 'string' ? data.detail : `Restart failed (${res.status}).`);
  }
}

export async function fetchCapabilities(): Promise<Capabilities> {
  const res = await fetch(`${BASE}/capabilities`);
  if (!res.ok) throw new Error(`Capabilities fetch failed: ${res.status}`);
  return res.json();
}

export async function fetchHealth(): Promise<HealthResponse> {
  const res = await fetch(`${BASE}/health`);
  if (!res.ok) throw new Error(`Health check failed: ${res.status}`);
  return res.json();
}

export async function fetchJobs(): Promise<Job[]> {
  const res = await fetch(`${BASE}/jobs`);
  if (!res.ok) throw new Error(`Failed to load jobs: ${res.status}`);
  const data: JobsResponse = await res.json();
  return data.jobs;
}

// ── Dashboard pins ───────────────────────────────────────────────────────
// Persisted server-side (memory_db kv) so Customize survives a reload and a
// second tab, unlike a browser-only setting the model never sees.

export type PinKind = 'run' | 'toggle';

export interface Pin {
  id: string;
  kind: PinKind;
  job: string;
  /** The job's module at pin time, kept even if the job stops being
   * registered later (module turned off/broken) so the card can still say
   * what to turn back on. */
  module: string;
  title: string;
  args: Record<string, unknown>;
}

/** null means nothing saved yet — the caller should seed defaults. */
export async function fetchPins(): Promise<Pin[] | null> {
  const res = await fetch(`${BASE}/pins`);
  if (!res.ok) return null;
  const data = await res.json();
  return data.pins ?? null;
}

export async function savePins(pins: Pin[]): Promise<void> {
  const res = await fetch(`${BASE}/pins`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ pins }),
  });
  if (!res.ok) {
    const body = await res.json().catch(() => ({}));
    throw new Error(body.detail ?? 'Could not save your dashboard.');
  }
}

export async function invokeJob(name: string, args: Record<string, unknown> = {}): Promise<InvokeResponse> {
  const res = await fetch(`${BASE}/invoke`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ name, args }),
  });
  if (!res.ok) {
    const err = await res.json().catch(() => ({ detail: res.statusText }));
    return { ok: false, result: '', error: err.detail ?? 'Request failed' };
  }
  return res.json();
}

export async function sendChat(message: string): Promise<ChatResponse> {
  const res = await fetch(`${BASE}/chat`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ message }),
  });
  if (!res.ok) throw new Error(`Chat failed: ${res.status}`);
  return res.json();
}

export async function clearChat(): Promise<void> {
  await fetch(`${BASE}/chat/clear`, { method: 'POST' });
}

export async function wipeData(): Promise<void> {
  const res = await fetch(`${BASE}/data/wipe`, { method: 'POST' });
  if (!res.ok) throw new Error(`Wipe failed: ${res.status}`);
}

export interface HistoryTurn {
  id: number | null;
  user: string;
  assistant: string;
  ts: string;
  calls?: ChatCall[];
  /** Set when Wony said this on its own (a reminder, a watcher): who raised it. */
  source?: string;
}

export async function fetchHistory(limit = 50): Promise<HistoryTurn[]> {
  const res = await fetch(`${BASE}/chat/history?limit=${limit}`);
  if (!res.ok) return [];
  const data = await res.json();
  return data.turns ?? [];
}

export type AssistantState = 'idle' | 'listening' | 'thinking' | 'speaking';

export type WsEvent =
  | ({ type: 'turn'; session_id?: string } & HistoryTurn)
  | ({ type: 'delta'; session_id: string; data: string })
  | ({ type: 'error'; session_id: string; data: string })
  | ({ type: 'state'; state: AssistantState })
  | ({ type: 'notification' } & Notification)
  | Diagnostic;

export interface TranscribeResult {
  text: string;
  warning?: string;
}

export async function transcribeAudio(blob: Blob): Promise<TranscribeResult> {
  const res = await fetch(`${BASE}/stt`, {
    method: 'POST',
    body: blob,
    headers: { 'Content-Type': blob.type || 'audio/webm' },
  });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(typeof data.detail === 'string' ? data.detail : `Voice input failed (${res.status}).`);
  return { text: data.text ?? '', warning: data.warning };
}

/** One socket for the whole app: chat streaming, the notification bell and
 * the diagnostics feed all ride it, so a lost connection is one reconnect
 * instead of three racing ones. */
export function connectSocket(handlers: {
  onTurn?: (turn: HistoryTurn, sessionId?: string) => void;
  onDelta?: (chunk: string, sessionId: string) => void;
  onError?: (message: string, sessionId: string) => void;
  onDiagnostic?: (d: Diagnostic) => void;
  onNotification?: (n: Notification) => void;
  onState?: (state: AssistantState) => void;
  onConnect?: () => void;
  onDisconnect?: () => void;
}): {
  send: (message: string, sessionId: string, attachments?: ChatAttachment[]) => void;
  stop: (sessionId: string) => void;
  disconnect: () => void;
} {
  let ws: WebSocket | null = null;
  let closed = false;
  let retryTimeout: ReturnType<typeof setTimeout> | null = null;
  let retryDelay = 3000;

  const wsUrl = `${location.protocol === 'https:' ? 'wss' : 'ws'}://${location.host}/api/ws`;

  function connect() {
    if (closed) return;
    ws = new WebSocket(wsUrl);

    ws.onopen = () => {
      retryDelay = 3000;
      handlers.onConnect?.();
    };

    ws.onmessage = (ev) => {
      try {
        const data = JSON.parse(ev.data) as WsEvent;
        if (data.type === 'diagnostic') {
          handlers.onDiagnostic?.(data as Diagnostic);
        } else if (data.type === 'delta') {
          handlers.onDelta?.(data.data, data.session_id);
        } else if (data.type === 'error') {
          handlers.onError?.(data.data, data.session_id);
        } else if (data.type === 'state') {
          handlers.onState?.((data as { type: 'state'; state: AssistantState }).state);
        } else if (data.type === 'notification') {
          handlers.onNotification?.(data as Notification);
        } else if (data.type === 'turn') {
          handlers.onTurn?.(data as HistoryTurn, (data as { session_id?: string }).session_id);
        }
      } catch {
        // ignore malformed
      }
    };

    ws.onclose = () => {
      ws = null;
      handlers.onDisconnect?.();
      if (!closed) {
        retryTimeout = setTimeout(() => {
          retryDelay = Math.min(retryDelay * 2, 30000);
          connect();
        }, retryDelay);
      }
    };

    ws.onerror = () => ws?.close();
  }

  connect();

  return {
    send(message: string, sessionId: string, attachments: ChatAttachment[] = []) {
      // Throws rather than doing nothing: a message that went nowhere left the
      // chat waiting for an answer that would never come.
      if (ws?.readyState !== WebSocket.OPEN) throw new Error('Not connected to Wony.');
      ws.send(JSON.stringify({ type: 'chat', message, session_id: sessionId, attachments }));
    },
    stop(sessionId: string) {
      if (ws?.readyState === WebSocket.OPEN) {
        ws.send(JSON.stringify({ type: 'stop', session_id: sessionId }));
      }
    },
    disconnect() {
      closed = true;
      if (retryTimeout) clearTimeout(retryTimeout);
      ws?.close();
    },
  };
}
