import { useCallback, useEffect, useState } from 'react';
import { WonyProvider } from './lib/wony';
import { useWony } from './lib/wonyContext';
import { TopBar, type View } from './components/TopBar';
import { ChatPanel } from './components/ChatPanel';
import { ConfirmModal } from './components/ConfirmModal';
import { Dashboard } from './views/Dashboard';
import { SmartHome } from './views/SmartHome';
import { Modules } from './views/Modules';
import { Macros } from './views/Macros';
import { Memory } from './views/Memory';
import { Errands } from './views/Errands';
import { Meetings } from './views/Meetings';
import { fetchErrands, fetchMeetings, type Errand, type Meetings as FoundMeetings } from './api';
import { usePolling } from './lib/usePolling';
import { Settings } from './views/Settings';

const TITLES: Record<View, [string, string]> = {
  dashboard: ['Dashboard', 'Pinned controls and live data'],
  home: ['Smart home', 'Your devices by room, or on a map of your home'],
  modules: ['Features', 'Run any command directly'],
  macros: ['Routines', 'Steps in plain words, run on tap or on a schedule'],
  errands: ['Errands', 'Long jobs that run in the background and ask before changing anything'],
  meetings: ['Meetings', 'Notes of what you recorded, written on this computer and summed up'],
  memory: ['About me', 'What Wony remembers, to correct or forget'],
  settings: ['Settings', 'Voice, integrations, accounts, and what Wony may do on its own'],
};

// #view, or #view/sub: a feature to open, or a mode of the Smart home page.
function parseHash(): { view: View; sub: string | null } {
  const raw = location.hash.replace(/^#/, '');
  const [view, sub] = raw.split('/');
  const known: View[] = ['dashboard', 'home', 'modules', 'macros', 'errands', 'meetings', 'memory', 'settings'];
  return {
    view: known.includes(view as View) ? (view as View) : 'dashboard',
    sub: sub ? decodeURIComponent(sub) : null,
  };
}

function AppShell() {
  const { jobs, jobsByName, routinesCount, pins } = useWony();
  const [{ view, sub }, setRoute] = useState(parseHash);
  const [editing, setEditing] = useState(false);

  // Read on every page, for the count of questions waiting; more often on its own.
  const [errands, setErrands] = useState<Errand[] | null>(null);
  const [errandsRead, setErrandsRead] = useState(0);
  const reloadErrands = useCallback(() => setErrandsRead((n) => n + 1), []);
  usePolling(
    () => fetchErrands().then((found) => found && setErrands(found)),
    view === 'errands' ? 3000 : 15000,
    errandsRead,
  );
  const asked = errands?.reduce((sum, errand) => sum + errand.questions.length, 0) ?? 0;

  // Read on every page too, for the red dot while a meeting is recorded.
  const hasMeetings = jobsByName.has('meeting');
  const [meetings, setMeetings] = useState<FoundMeetings | null>(null);
  const [meetingsRead, setMeetingsRead] = useState(0);
  const reloadMeetings = useCallback(() => setMeetingsRead((n) => n + 1), []);
  usePolling(
    () => (hasMeetings ? fetchMeetings().then((found) => found && setMeetings(found)) : undefined),
    view === 'meetings' ? 3000 : 5000,
    `${hasMeetings}-${meetingsRead}`,
  );

  useEffect(() => {
    const onHashChange = () => setRoute(parseHash());
    window.addEventListener('hashchange', onHashChange);
    return () => window.removeEventListener('hashchange', onHashChange);
  }, []);

  const navigate = useCallback((next: View) => {
    location.hash = next;
  }, []);

  const openModule = useCallback((key: string) => {
    location.hash = `modules/${encodeURIComponent(key)}`;
  }, []);

  const [title, subtitle] = TITLES[view];

  return (
    <div className="h-screen grid min-w-0" style={{ gridTemplateColumns: 'minmax(0,1fr) minmax(360px,500px)' }}>
      <main className="overflow-auto min-w-0">
        <TopBar
          view={view}
          onNavigate={navigate}
          onOpenModule={openModule}
          counts={{ dashboard: pins?.length ?? 0, modules: jobs.length, macros: routinesCount, errands: asked || undefined }}
          recording={!!meetings?.recording}
        />

        <header className="flex items-end justify-between gap-4 flex-wrap px-8 pt-6.5 pb-4.5">
          <div className="flex flex-col gap-0.5">
            <h1 className="m-0 text-[28px] font-bold tracking-tight">{title}</h1>
            <span className="text-sm text-muted">{subtitle}</span>
          </div>
          {view === 'dashboard' && (
            <button
              onClick={() => setEditing((v) => !v)}
              className="border rounded-full px-4 py-2 text-sm font-semibold"
              style={{
                borderColor: 'var(--color-pink-border-2)',
                background: editing ? 'var(--color-pink-soft)' : 'var(--color-surface)',
                color: 'var(--color-red)',
              }}
            >
              {editing ? 'Done' : 'Customize'}
            </button>
          )}
        </header>

        {view === 'dashboard' && <Dashboard editing={editing} />}
        {view === 'home' && <SmartHome mode={sub} />}
        {view === 'modules' && (
          <Modules selectedModule={sub} onSelectModule={(key) => (location.hash = `modules/${encodeURIComponent(key)}`)} />
        )}
        {view === 'macros' && <Macros />}
        {view === 'errands' && <Errands errands={errands} reload={reloadErrands} />}
        {view === 'meetings' && <Meetings found={meetings} reload={reloadMeetings} />}
        {view === 'memory' && <Memory />}
        {view === 'settings' && <Settings />}
      </main>

      <ChatPanel />
      <ConfirmModal />
    </div>
  );
}

export default function App() {
  return (
    <WonyProvider>
      <AppShell />
    </WonyProvider>
  );
}
