import { useCallback, useEffect, useState } from 'react';
import { fetchPanel } from '../../api';
import type { TaskRow, TasksPanel } from '../../api';
import { useWony } from '../../lib/wonyContext';
import { moduleHealthState } from '../../lib/moduleHealth';
import { CARD, SectionLabel } from '../../components/ui';

const POLL_MS = 60 * 1000;
const TASK_JOBS: Record<string, string> = { tasks: 'manage_tasks', todo: 'manage_todo' };

function dueLabel(due: string): { text: string; late: boolean } {
  const day = new Date(`${due}T00:00:00`);
  const today = new Date();
  today.setHours(0, 0, 0, 0);
  return {
    text: day.toLocaleDateString([], { day: 'numeric', month: 'short' }),
    late: day.getTime() < today.getTime(),
  };
}

// A job's answer is a sentence, sometimes with a fenced task title after it.
const firstLine = (text: string) => text.split('\n')[0].split('<<<')[0].trim();

export function Todo() {
  const { runJob, jobRanAt, health } = useWony();
  const [panel, setPanel] = useState<TasksPanel | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [draft, setDraft] = useState('');
  const [note, setNote] = useState<string | null>(null);

  const load = useCallback(() => {
    fetchPanel<TasksPanel>('tasks').then((r) => {
      setPanel(r.data);
      setError(r.error ?? r.data?.error ?? null);
    });
  }, []);

  useEffect(() => {
    load();
    const poll = setInterval(load, POLL_MS);
    return () => clearInterval(poll);
  }, [load, jobRanAt]);

  const tick = (task: TaskRow) => {
    runJob(TASK_JOBS[task.module], { action: 'done', query: task.title, account: task.account }, { from: 'Dashboard' })
      .then((res) => setNote(res.error ?? (res.result.startsWith('Ticked off') ? null : firstLine(res.result))))
      .finally(load);
  };

  // New tasks go to whichever to-do module is working, Google's first.
  const addModule = Object.keys(TASK_JOBS).find((m) => moduleHealthState(m, health) === 'ok');

  const add = () => {
    const title = draft.trim();
    if (!title || !addModule) return;
    setDraft('');
    runJob(TASK_JOBS[addModule], { action: 'add', title }, { from: 'Dashboard' })
      .then((res) => setNote(res.error ?? (res.result.startsWith('Added') ? null : firstLine(res.result))))
      .finally(load);
  };

  const tasks = panel?.tasks ?? [];
  const more = (panel?.total ?? 0) - tasks.length;

  return (
    <div className={`${CARD} p-4.5 flex flex-col gap-3`}>
      <div className="flex justify-between items-center">
        <SectionLabel>To-do</SectionLabel>
        {panel && panel.total > 0 && <span className="text-xs text-muted">{panel.total} open</span>}
      </div>
      {error ? (
        <span className="text-sm text-muted">{error}</span>
      ) : tasks.length === 0 ? (
        <span className="text-sm text-muted">{panel ? 'Nothing to do.' : 'Checking your tasks…'}</span>
      ) : (
        tasks.map((task) => {
          const due = task.due ? dueLabel(task.due) : null;
          return (
            <div key={`${task.module}:${task.account}:${task.list}:${task.title}`} className="flex items-baseline gap-2.5">
              <input
                type="checkbox"
                checked={false}
                onChange={() => tick(task)}
                aria-label={`Mark ${task.title} done`}
                className="accent-accent w-4 h-4 shrink-0 translate-y-0.5"
              />
              <span className="text-[15px] font-medium truncate flex-1 min-w-0">{task.title}</span>
              {due && (
                <span className={`font-mono text-xs whitespace-nowrap ${due.late ? 'text-red' : 'text-muted'}`}>{due.text}</span>
              )}
            </div>
          );
        })
      )}
      {more > 0 && <span className="text-xs text-muted">…and {more} more</span>}
      {note && <span className="text-xs text-red">{note}</span>}
      {addModule && (
        <div className="flex gap-1.5">
          <input
            value={draft}
            onChange={(e) => setDraft(e.target.value)}
            onKeyDown={(e) => e.key === 'Enter' && add()}
            placeholder="Add a task"
            aria-label="Add a task"
            className="flex-1 min-w-0 border rounded-[9px] px-2.5 py-2 text-sm"
            style={{ borderColor: 'var(--color-border)' }}
          />
          <button onClick={add} className="border-0 bg-accent text-on-accent rounded-[9px] px-3 py-2 text-sm font-semibold">
            Add
          </button>
        </div>
      )}
    </div>
  );
}
