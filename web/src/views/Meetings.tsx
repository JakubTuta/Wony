import { useState } from 'react';
import {
  addMeetingActions,
  fetchTranscript,
  redoMeeting,
  startMeeting,
  stopMeeting,
  type Meeting,
  type Meetings as Found,
  type MeetingStatus,
} from '../api';
import { useWony } from '../lib/wonyContext';
import { Button, CARD, Pill, Resting } from '../components/ui';

const STATUS: Record<MeetingStatus, [string, 'neutral' | 'pink' | 'teal' | 'error']> = {
  recording: ['Recording', 'pink'],
  writing: ['Writing notes', 'teal'],
  done: ['Done', 'neutral'],
  failed: ['Failed', 'error'],
};

function asText(meeting: Meeting): string {
  const list = (title: string, items: string[]) => (items.length ? `\n\n${title}:\n${items.map((i) => `- ${i}`).join('\n')}` : '');
  return `${meeting.title}\n${meeting.summary}${list('Decisions', meeting.decisions)}${list('To do', meeting.actions)}`;
}

function Card({ meeting, reload }: { meeting: Meeting; reload: () => void }) {
  const { runJob } = useWony();
  const [transcript, setTranscript] = useState<string | null>(null);
  const [said, setSaid] = useState('');
  const [label, tone] = STATUS[meeting.status];
  const when = new Date(meeting.started).toLocaleString([], { dateStyle: 'medium', timeStyle: 'short' });

  const toggleTranscript = () => {
    if (transcript !== null) setTranscript(null);
    else fetchTranscript(meeting.id).then(setTranscript);
  };

  return (
    <div className={`${CARD} p-4.5 flex flex-col gap-3`}>
      <div className="flex justify-between items-start gap-3">
        <div className="flex flex-col min-w-0">
          <span className="text-base font-bold break-words">{meeting.title}</span>
          <span className="font-mono text-xs text-muted">
            {when}
            {meeting.status !== 'recording' && ` · ${meeting.minutes} min`}
            {meeting.cost >= 0.005 && ` · $${meeting.cost.toFixed(2)}`}
          </span>
        </div>
        <span className="shrink-0 whitespace-nowrap">
          <Pill tone={tone}>{label}</Pill>
        </span>
      </div>

      {meeting.error && <span className="text-sm text-red break-words">{meeting.error}</span>}
      {meeting.summary && <span className="text-sm text-body2 leading-relaxed break-words">{meeting.summary}</span>}
      {([['Decisions', meeting.decisions], ['To do', meeting.actions]] as const).map(
        ([title, items]) =>
          items.length > 0 && (
            <div key={title} className="text-sm">
              <span className="font-semibold">{title}</span>
              <ul className="m-0 mt-1 pl-5 flex flex-col gap-0.5">
                {items.map((item, i) => (
                  <li key={i} className="break-words">{item}</li>
                ))}
              </ul>
            </div>
          ),
      )}

      {transcript !== null && (
        <pre className="m-0 max-h-80 overflow-auto whitespace-pre-wrap break-words text-xs border-t border-border pt-3">
          {transcript || 'No transcript.'}
        </pre>
      )}
      {said && <span className="text-xs text-muted">{said}</span>}

      <div className="flex flex-wrap items-center gap-2">
        {meeting.actions.length > 0 && !meeting.actions_added && (
          <Button onClick={() => addMeetingActions(meeting.id).then((m) => { setSaid(m); reload(); })}>Add to my tasks</Button>
        )}
        {meeting.status === 'failed' && (
          <Button onClick={() => redoMeeting(meeting.id).then((m) => { setSaid(m); reload(); })}>Try again</Button>
        )}
        {meeting.status === 'done' && (
          <Button variant="soft" onClick={() => navigator.clipboard.writeText(asText(meeting)).then(() => setSaid('Copied.'))}>
            Copy
          </Button>
        )}
        {(meeting.status === 'done' || meeting.status === 'failed') && (
          <Button variant="soft" onClick={toggleTranscript}>
            {transcript === null ? 'Transcript' : 'Hide transcript'}
          </Button>
        )}
        {meeting.status !== 'recording' && (
          <button
            onClick={() =>
              runJob(
                'meeting',
                { action: 'delete', which: String(meeting.id) },
                { from: 'Meetings', title: `Delete the notes of “${meeting.title}”?` },
              ).then(reload)
            }
            className="border-0 bg-transparent text-red rounded-[9px] px-2.5 py-2 text-sm font-semibold ml-auto"
          >
            Delete
          </button>
        )}
      </div>
    </div>
  );
}

export function Meetings({ found, reload }: { found: Found | null; reload: () => void }) {
  const [said, setSaid] = useState('');

  if (!found) return <Resting title="Loading…" />;
  const recording = found.recording !== null;

  return (
    <div className="px-8 pb-10 flex flex-col gap-3">
      <div className={`${CARD} p-4.5 flex items-center justify-between gap-4 flex-wrap`}>
        <span className="text-sm text-body2 max-w-[60ch]">
          {said || 'Tell the others before you record them: in many places it is illegal to record people without their consent.'}
        </span>
        <Button onClick={() => (recording ? stopMeeting() : startMeeting()).then((m) => { setSaid(m); reload(); })}>
          {recording ? 'Stop the notes' : 'Take notes'}
        </Button>
      </div>
      {found.meetings.map((meeting) => (
        <Card key={meeting.id} meeting={meeting} reload={reload} />
      ))}
      {found.meetings.length === 0 && <Resting title="No meeting notes yet." />}
    </div>
  );
}
