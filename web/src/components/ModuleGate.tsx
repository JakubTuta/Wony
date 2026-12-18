import type { ReactNode } from 'react';
import { useWony } from '../lib/wonyContext';
import { anyModuleHealth, moduleMessage } from '../lib/moduleHealth';
import { CARD } from './ui';

/** Blurs and dims whatever it wraps, with a reason overlaid on top, instead
 * of replacing it outright — the shape of the real widget (its own empty/
 * error layout included) stays visible so the page never looks broken.
 *
 * Shared by ModuleGate (config says the module is broken) and any widget
 * that also needs this look when config says "enabled" but the live check —
 * a fetch the config can't see, e.g. is Home Assistant answering right
 * now — says otherwise. */
export function Gated({
  blocked,
  message,
  fullRow,
  children,
}: {
  blocked: boolean;
  message: string;
  fullRow?: boolean;
  children: ReactNode;
}) {
  // One tree shape whether blocked or not: swapping wrappers would unmount
  // the widget, and every widget fetches its panel on mount. `contents` keeps
  // the unblocked layout identical to having no wrapper at all.
  return (
    <div
      className={blocked ? 'relative' : 'contents'}
      style={blocked && fullRow ? { gridColumn: '1 / -1', minWidth: 0 } : undefined}
    >
      <div
        className={blocked ? 'pointer-events-none select-none opacity-40 blur-[2px]' : 'contents'}
        aria-hidden={blocked || undefined}
      >
        {children}
      </div>
      {blocked && (
        <div className="absolute inset-0 flex items-center justify-center p-4">
          <div className={`${CARD} px-4 py-3 text-center max-w-[85%] shadow-sm`}>
            <span className="text-sm font-medium">{message}</span>
          </div>
        </div>
      )}
    </div>
  );
}

/** Wraps a dashboard widget. It is shown when any of its modules works (Gmail
 * or Outlook for the inbox), kept blurred with the reason when one is on but
 * failing, and left off the page when every one is switched off — Features is
 * where a module is discovered, not a wall of dead cards. */
export function ModuleGate({
  modules,
  label,
  fullRow,
  children,
}: {
  modules: string[];
  label: string;
  fullRow?: boolean;
  children: ReactNode;
}) {
  const { health, settings } = useWony();

  // Until health arrives every module reads "off"; showing nothing then beats
  // flashing widgets that vanish a moment later.
  if (health === null) return null;
  const { state, explain } = anyModuleHealth(modules, health);
  if (state === 'off') return null;

  return (
    <Gated blocked={state !== 'ok'} message={moduleMessage(explain, health, settings?.modules, label)} fullRow={fullRow}>
      {children}
    </Gated>
  );
}
