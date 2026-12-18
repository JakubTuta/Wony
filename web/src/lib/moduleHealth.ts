import type { HealthResponse, SettingsModule } from '../api';

export type ModuleHealthState = 'ok' | 'off' | 'broken';

/** 'off' covers both "never turned on" and "no status yet" (same message to
 * the user either way); 'broken' covers misconfigured/unavailable/error. */
export function moduleHealthState(key: string, health: HealthResponse | null): ModuleHealthState {
  const status = health?.modules[key]?.status;
  if (status === 'enabled') return 'ok';
  if (!status || status === 'disabled') return 'off';
  return 'broken';
}

/** Several modules that can each provide the same thing (Gmail or Outlook):
 * ok when any works, off when all are off, otherwise broken. `explain` is the
 * one whose message to show. */
export function anyModuleHealth(
  keys: string[],
  health: HealthResponse | null,
): { state: ModuleHealthState; explain: string } {
  const states = keys.map((key) => moduleHealthState(key, health));
  const ok = states.indexOf('ok');
  if (ok >= 0) return { state: 'ok', explain: keys[ok] };
  const broken = states.indexOf('broken');
  if (broken >= 0) return { state: 'broken', explain: keys[broken] };
  return { state: 'off', explain: keys[0] };
}

export function moduleMessage(
  key: string,
  health: HealthResponse | null,
  modules: SettingsModule[] | undefined,
  fallbackLabel: string,
): string {
  const label = modules?.find((m) => m.key === key)?.label ?? fallbackLabel;
  if (moduleHealthState(key, health) === 'off') return `Turn on ${label} in Features to see this.`;
  return health?.modules[key]?.reason || `${label} isn't working right now.`;
}
