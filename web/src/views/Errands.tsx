import { answerErrand, stopErrand, type Errand, type ErrandStatus } from '../api';
import { Markdown } from '../components/Markdown';
import { Button, CARD, Pill, Resting } from '../components/ui';

const STATUS: Record<ErrandStatus, [string, 'neutral' | 'pink' | 'teal' | 'error']> = {
  queued: ['Waiting to start', 'neutral'],
  running: ['Working', 'teal'],
  waiting: ['Needs your answer', 'pink'],
  done: ['Done', 'neutral'],
  failed: ['Failed', 'error'],
  stopped: ['Stopped', 'neutral'],
};

const OPEN: ErrandStatus[] = ['queued', 'running', 'waiting'];

function Card({ errand, reload }: { errand: Errand; reload: () => void }) {
  const [label, tone] = STATUS[errand.status];
  const open = OPEN.includes(errand.status);

  return (
    <div className={`${CARD} p-4.5 flex flex-col gap-3`}>
      <div className="flex justify-between items-start gap-3">
        <span className="text-base font-bold break-words min-w-0">{errand.goal}</span>
        <span className="shrink-0 whitespace-nowrap">
          <Pill tone={tone}>{label}</Pill>
        </span>
      </div>

      {errand.plan.length > 0 && (
        <ol className="m-0 p-0 list-none flex flex-col gap-1 text-sm">
          {errand.plan.map((step, i) => (
            <li key={i} className={`flex gap-2 ${i < errand.step ? 'text-muted' : 'text-body2'}`}>
              <span className="font-mono w-4 shrink-0">{i < errand.step ? '✓' : i + 1}</span>
              <span className={errand.status === 'running' && i === errand.step ? 'font-semibold' : ''}>{step}</span>
            </li>
          ))}
        </ol>
      )}

      {errand.questions.map((question) => (
        <div key={question.id} className="rounded-[9px] bg-pink-faint p-3 flex flex-col gap-2">
          <span className="text-sm font-semibold text-label-red">May I do this?</span>
          <span className="text-sm break-words">{question.text}</span>
          <div className="flex gap-2">
            <Button onClick={() => answerErrand(question.id, true).then(reload)}>Yes</Button>
            <Button variant="ghost" onClick={() => answerErrand(question.id, false).then(reload)}>
              No
            </Button>
          </div>
        </div>
      ))}

      {errand.result && (
        <div className="text-sm border-t border-border pt-3 break-words">
          <Markdown text={errand.result} />
        </div>
      )}

      <div className="flex items-center justify-between gap-3">
        <span className="font-mono text-xs text-muted">
          {errand.updated.replace('T', ' ').slice(0, 16)}
          {errand.cost >= 0.005 && ` · $${errand.cost.toFixed(2)}`}
        </span>
        {open && (
          <Button variant="ghost" onClick={() => stopErrand(errand.id).then(reload)}>
            Stop
          </Button>
        )}
      </div>
    </div>
  );
}

export function Errands({ errands, reload }: { errands: Errand[] | null; reload: () => void }) {
  if (errands === null) return <Resting title="Loading…" />;
  if (errands.length === 0) {
    return (
      <Resting title="No errands yet.">
        Ask for something long in the chat, such as “compare three quiet dishwashers in the background”.
      </Resting>
    );
  }
  return (
    <div className="px-8 pb-10 grid gap-3 items-start" style={{ gridTemplateColumns: 'repeat(auto-fill, minmax(340px, 1fr))' }}>
      {errands.map((errand) => (
        <Card key={errand.id} errand={errand} reload={reload} />
      ))}
    </div>
  );
}
