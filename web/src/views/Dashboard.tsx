import { ModuleGate } from '../components/ModuleGate';
import { QuickControls } from './dashboard/QuickControls';
import { NowPlaying } from './dashboard/NowPlaying';
import { Agenda } from './dashboard/Agenda';
import { Weather } from './dashboard/Weather';
import { PC } from './dashboard/PC';
import { Home } from './dashboard/Home';
import { Reminders } from './dashboard/Reminders';
import { Todo } from './dashboard/Todo';
import { Shopping } from './dashboard/Shopping';
import { Inbox } from './dashboard/Inbox';
import { Watches } from './dashboard/Watches';

export function Dashboard({ editing }: { editing: boolean }) {
  return (
    <div className="px-8 pb-10 flex flex-col gap-7">
      <QuickControls editing={editing} />

      <section className="grid gap-3" style={{ gridTemplateColumns: 'repeat(auto-fit, minmax(300px, 1fr))' }}>
        <ModuleGate modules={['spotify']} label="Now playing">
          <NowPlaying />
        </ModuleGate>
        <ModuleGate modules={['calendar', 'outlook_calendar']} label="Agenda">
          <Agenda />
        </ModuleGate>
        <ModuleGate modules={['basics']} label="Weather">
          <Weather />
        </ModuleGate>
        <ModuleGate modules={['pc']} label="This PC">
          <PC />
        </ModuleGate>
        <ModuleGate modules={['scheduler']} label="Timers & reminders">
          <Reminders />
        </ModuleGate>
        <Watches />
        <ModuleGate modules={['tasks', 'todo']} label="To-do">
          <Todo />
        </ModuleGate>
        <ModuleGate modules={['notes']} label="Shopping">
          <Shopping />
        </ModuleGate>
        <ModuleGate modules={['gmail', 'outlook']} label="Inbox">
          <Inbox />
        </ModuleGate>
        <ModuleGate modules={['home_assistant']} label="Home" fullRow>
          <Home />
        </ModuleGate>
      </section>
    </div>
  );
}
