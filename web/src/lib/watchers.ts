// What the user calls each watcher in helpers/automation/triggers.py; the names are internal.
const WATCHER_LABELS: Record<string, string> = {
  event_soon: 'meeting reminder',
  leave_time: 'time to leave',
  new_email: 'new mail',
  new_event: 'new calendar event',
};

/** The modules that can raise each watcher; it means nothing with none of them on. */
export const WATCHER_NEEDS: Record<string, string[]> = {
  event_soon: ['calendar', 'outlook_calendar'],
  leave_time: ['calendar', 'outlook_calendar'],
  new_email: ['gmail', 'outlook'],
  new_event: ['calendar', 'outlook_calendar'],
};

/** "trigger:event_soon" reads "meeting reminder"; any other source is left as it is. */
export function sourceLabel(source: string): string {
  // The number after it says which question a "yes" answers.
  if (source.startsWith('errand-question:')) return 'errand';
  if (!source.startsWith('trigger:')) return source;
  const name = source.slice('trigger:'.length);
  if (name.startsWith('watch:')) return 'watch';
  return WATCHER_LABELS[name] ?? name;
}
