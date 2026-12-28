import { useCallback, useEffect, useState } from 'react';
import { Check, Loader2, Plus, RotateCw, Star } from 'lucide-react';
import { fetchPanel, fetchSettings, invokeJob, saveSettings } from '../api';
import type { Account, AccountsPanel, Provider, SettingField, SettingsResponse } from '../api';
import { useWony } from '../lib/wonyContext';
import { CARD, SectionLabel } from '../components/ui';
import { inputClass, SettingRow, type Draft } from '../components/SettingField';
import { RestartButton } from '../components/RestartButton';

export function Settings() {
  const { requestConfirm, wipeAllData } = useWony();
  const [data, setData] = useState<SettingsResponse | null>(null);
  const [draft, setDraft] = useState<Draft>({});
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [saved, setSaved] = useState<'none' | 'ok' | 'restart'>('none');

  useEffect(() => {
    fetchSettings().then(setData).catch((e) => setError(e instanceof Error ? e.message : String(e)));
  }, []);

  if (error && !data) return <p className="px-8 text-sm text-red">{error}</p>;
  if (!data) return <p className="px-8 text-sm text-muted">…</p>;

  const dirty = Object.keys(draft).length > 0;
  const set = (key: string, value: string | number | boolean | null) => {
    setSaved('none');
    setDraft((prev) => ({ ...prev, [key]: value }));
  };

  const save = async () => {
    setSaving(true);
    setError(null);
    try {
      const result = await saveSettings(draft);
      setData(await fetchSettings());
      setDraft({});
      setSaved(result.restart_required ? 'restart' : 'ok');
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setSaving(false);
    }
  };

  const valueOf = (field: SettingField) => (field.key in draft ? draft[field.key] : field.value);

  return (
    <div className="px-8 pb-10 flex flex-col gap-6 max-w-2xl">
      {data.sections.map((section) => {
        // A field scoped to one module lives on that module's own page in
        // Features instead — configuring it and turning the module on
        // or off happen in the same place there.
        const fields = section.fields.filter((f) => f.modules.length === 0);
        if (fields.length === 0) return null;
        return (
          <div key={section.title} className="flex flex-col gap-2">
            <SectionLabel>{section.title}</SectionLabel>
            <div className={`${CARD} divide-y`} style={{ borderColor: 'var(--color-border)' }}>
              {fields.map((field) => (
                <SettingRow key={field.key} field={field} value={valueOf(field)} onChange={set} />
              ))}
            </div>
            {section.title === 'AI' && data.usage && <p className="text-xs text-muted px-1">{data.usage}</p>}
          </div>
        );
      })}

      {error && <p className="text-xs text-red">{error}</p>}

      <div className="flex items-center gap-3">
        <button
          onClick={save}
          disabled={!dirty || saving}
          className="border-0 bg-accent text-on-accent rounded-[9px] px-4 py-2.5 text-sm font-semibold disabled:opacity-40 flex items-center gap-2"
        >
          {saving ? <Loader2 size={14} className="animate-spin" /> : null}
          Save changes
        </button>
        {saved === 'ok' && (
          <span className="flex items-center gap-1.5 text-xs text-ok">
            <Check size={13} /> Saved.
          </span>
        )}
        {saved === 'restart' && (
          <>
            <span className="flex items-center gap-1.5 text-xs text-red">
              <RotateCw size={13} /> Saved — restart Wony for all of it to take effect.
            </span>
            <RestartButton />
          </>
        )}
      </div>

      <p className="text-[11px] text-muted">Settings are saved on this computer only.</p>

      <Accounts />

      <div className="flex flex-col gap-2">
        <SectionLabel>Data</SectionLabel>
        <div className={`${CARD} p-4 flex items-center justify-between gap-3`}>
          <div className="flex flex-col gap-0.5">
            <span className="text-sm font-semibold">Wipe all data</span>
            <span className="text-xs text-muted">
              Messages, saved facts, reminders, routines, notes and logs — gone for good.
              API keys and account sign-ins stay; remove those from Features or the account list above.
            </span>
          </div>
          <button
            onClick={() =>
              requestConfirm({
                title: 'Wipe all data?',
                sig: 'wipe_data()',
                onConfirm: wipeAllData,
              })
            }
            className="border-0 bg-transparent text-red rounded-[9px] px-3.5 py-2 text-sm font-semibold shrink-0"
          >
            Wipe data
          </button>
        </div>
      </div>
    </div>
  );
}

/** The name the server stores for a label (helpers/providers/accounts._safe): names are
 * unique across Google and Microsoft, so the form checks this before asking. */
const accountKey = (label: string) => label.trim().replace(/ /g, '_').toLowerCase();

const PROVIDER_LABEL: Record<Provider, string> = { google: 'Google', microsoft: 'Microsoft' };

function Accounts() {
  const [panel, setPanel] = useState<AccountsPanel | null>(null);
  const [loading, setLoading] = useState(true);
  const [open, setOpen] = useState<string | null>(null);
  const [adding, setAdding] = useState(false);
  const [working, setWorking] = useState('');
  const [note, setNote] = useState<string | null>(null);

  const refresh = useCallback(() => {
    fetchPanel<AccountsPanel>('accounts').then((result) => {
      setPanel(result.data);
      setLoading(false);
    });
  }, []);

  useEffect(() => {
    refresh();
  }, [refresh]);

  const run = async (name: string, args: Record<string, string>, waiting: string) => {
    setWorking(waiting);
    setNote(null);
    const result = await invokeJob(name, args);
    setWorking('');
    setNote(result.error ?? result.result);
    refresh();
  };

  if (loading || !panel) return null;

  return (
    <div className="flex flex-col gap-2">
      <SectionLabel>Accounts</SectionLabel>
      <div className="flex flex-col gap-2.5">
        {working && <p className="text-xs text-muted bg-page rounded-lg px-3 py-2">{working}</p>}
        {note && (
          <button onClick={() => setNote(null)} className={`${CARD} text-left px-3 py-2`}>
            <p className="text-xs whitespace-pre-wrap">{note}</p>
          </button>
        )}

        {panel.accounts.map((account) => (
          <AccountRow
            key={account.name}
            account={account}
            expanded={open === account.name}
            busy={!!working}
            accounts={panel.accounts}
            onToggle={() => setOpen(open === account.name ? null : account.name)}
            onRun={run}
          />
        ))}

        {adding ? (
          <AddForm
            busy={!!working}
            providers={panel.providers}
            accounts={panel.accounts}
            onCancel={() => setAdding(false)}
            onAdd={async (name, provider) => {
              setAdding(false);
              await run('manage_accounts', { action: 'add', name, provider }, `Adding ${name} — finish signing in with ${panel.providers[provider].label} in the browser window.`);
            }}
          />
        ) : (
          <button onClick={() => setAdding(true)} disabled={!!working} className={`${CARD} flex items-center justify-center gap-1.5 px-3 py-2.5 text-sm text-teal disabled:opacity-40`}>
            <Plus size={15} />
            Add account
          </button>
        )}
      </div>
    </div>
  );
}

function AccountRow({
  account,
  expanded,
  busy,
  accounts,
  onToggle,
  onRun,
}: {
  account: Account;
  expanded: boolean;
  busy: boolean;
  accounts: Account[];
  onToggle: () => void;
  onRun: (name: string, args: Record<string, string>, waiting: string) => void;
}) {
  const [confirming, setConfirming] = useState(false);
  const [rename, setRename] = useState('');
  const renameTaken = takenBy(accounts, rename);
  const signIn = () =>
    onRun('manage_accounts', { action: 'authorize', name: account.name }, `Signing in ${account.name} — finish in the browser window.`);

  return (
    <div className={CARD}>
      <button onClick={onToggle} className="w-full text-left px-3 py-2.5 flex items-center gap-2">
        <div className="flex-1 min-w-0">
          <div className="text-sm flex items-center gap-1.5">
            {account.primary && <Star size={12} className="text-accent fill-accent shrink-0" />}
            {account.name}
            <span className="text-[10px] uppercase tracking-wide text-muted border rounded px-1" style={{ borderColor: 'var(--color-border)' }}>
              {account.provider === 'google' ? 'Google' : 'Microsoft'}
            </span>
          </div>
          <div className={`text-xs truncate ${account.needs_sign_in ? 'text-red' : 'text-muted'}`}>
            {account.needs_sign_in
              ? 'Needs signing in'
              : account.email || 'Signed in'}
          </div>
        </div>
      </button>
      {account.needs_sign_in && !expanded && (
        <div className="px-3 pb-3">
          <SmallAction busy={busy} onClick={signIn}>Sign in again</SmallAction>
        </div>
      )}
      {expanded && (
        <div className="px-3 pb-3 flex flex-col gap-1.5" style={{ borderTop: '1px solid var(--color-divider)', paddingTop: 10 }}>
          <SmallAction busy={busy} onClick={signIn}>
            Sign in again
          </SmallAction>
          {!account.primary && (
            <SmallAction busy={busy} onClick={() => onRun('manage_accounts', { action: 'set_primary', name: account.name }, 'Setting default…')}>
              Make this the default account
            </SmallAction>
          )}
          <div className="flex gap-1.5">
            <input value={rename} onChange={(e) => setRename(e.target.value)} placeholder="New name" className={`${inputClass} flex-1`} />
            <SmallAction
              busy={busy || !rename.trim() || !!renameTaken}
              onClick={() => {
                onRun('manage_accounts', { action: 'rename', name: account.name, new_name: rename.trim() }, 'Renaming…');
                setRename('');
              }}
            >
              Rename
            </SmallAction>
          </div>
          {renameTaken && <TakenNote account={renameTaken} />}
          {confirming ? (
            <div className="flex gap-1.5">
              <SmallAction
                busy={busy}
                danger
                onClick={() => {
                  setConfirming(false);
                  onRun('manage_accounts', { action: 'remove', name: account.name }, 'Removing…');
                }}
              >
                Yes, remove it
              </SmallAction>
              <SmallAction busy={busy} onClick={() => setConfirming(false)}>Cancel</SmallAction>
            </div>
          ) : (
            <SmallAction busy={busy} danger onClick={() => setConfirming(true)}>Remove account</SmallAction>
          )}
        </div>
      )}
    </div>
  );
}

/** The existing account a label would collide with, if any. */
function takenBy(accounts: Account[], label: string): Account | undefined {
  const key = accountKey(label);
  return key ? accounts.find((a) => a.name === key) : undefined;
}

function TakenNote({ account }: { account: Account }) {
  return (
    <p className="text-xs text-red">
      You already have a {PROVIDER_LABEL[account.provider]} account called "{account.name}". Account names can't repeat, even
      across Google and Microsoft — pick a different one.
    </p>
  );
}

function AddForm({
  busy,
  providers,
  accounts,
  onAdd,
  onCancel,
}: {
  busy: boolean;
  providers: AccountsPanel['providers'];
  accounts: Account[];
  onAdd: (name: string, provider: Provider) => void;
  onCancel: () => void;
}) {
  const [name, setName] = useState('');
  const [provider, setProvider] = useState<Provider>('google');
  const info = providers[provider];
  const taken = takenBy(accounts, name);
  return (
    <div className={`${CARD} p-3 flex flex-col gap-2`}>
      <div className="flex gap-1.5">
        {(Object.keys(providers) as Provider[]).map((key) => (
          <button
            key={key}
            onClick={() => setProvider(key)}
            className={`px-3 py-1.5 rounded-lg border text-xs ${provider === key ? 'text-accent' : 'text-muted'}`}
            style={{ borderColor: provider === key ? 'var(--color-accent)' : 'var(--color-border)' }}
          >
            {providers[key].label}
          </button>
        ))}
      </div>
      <input autoFocus value={name} onChange={(e) => setName(e.target.value)} placeholder="Short label — work, personal" className={inputClass} />
      {taken && <TakenNote account={taken} />}
      {info.problem ? (
        <p className="text-xs text-red bg-pink-faint rounded-lg px-3 py-2">{info.problem}</p>
      ) : (
        <p className="text-xs text-muted">A browser window opens for you to sign in with {info.label}.</p>
      )}
      <div className="flex gap-1.5">
        <SmallAction busy={busy || !name.trim() || !!taken || !!info.problem} onClick={() => onAdd(name.trim(), provider)}>Add and sign in</SmallAction>
        <SmallAction busy={busy} onClick={onCancel}>Cancel</SmallAction>
      </div>
    </div>
  );
}

function SmallAction({ children, onClick, busy, danger = false }: { children: React.ReactNode; onClick: () => void; busy: boolean; danger?: boolean }) {
  return (
    <button
      onClick={onClick}
      disabled={busy}
      className="px-3 py-1.5 rounded-lg border text-xs disabled:opacity-40"
      style={{ borderColor: danger ? 'var(--color-pink-border-2)' : 'var(--color-border)', color: danger ? 'var(--color-red)' : 'var(--color-muted)' }}
    >
      {children}
    </button>
  );
}
