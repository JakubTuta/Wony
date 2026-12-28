import { useEffect, useRef, useState } from 'react';
import { Paperclip, X } from 'lucide-react';
import { fetchConfig, transcribeAudio } from '../api';
import type { AppConfig, ChatAttachment, ChatCall } from '../api';
import { useWony } from '../lib/wonyContext';
import type { ChatMessage } from '../lib/wonyContext';
import { humanize, readableArgs, signature } from '../lib/jobs';
import { Markdown } from './Markdown';
import { WelcomeCard } from './WelcomeCard';

const WHAT_CAN_YOU_DO = 'What can you do?';

// The same limits as helpers/ai/attachments.py: more is refused there.
const MAX_FILES = 4;
const MAX_FILE_BYTES = 10 * 1024 * 1024;
// A phone photo is larger than anything the AI needs to read it: shrink it here.
const SHRINK_ABOVE_BYTES = 1.5 * 1024 * 1024;
const SHRUNK_EDGE = 1600;
const ACCEPTED = 'image/*,.pdf,.txt,.md,.csv,.docx,.xlsx,.pptx,.html,.json';

function toBase64(blob: Blob): Promise<string> {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve(String(reader.result).split(',', 2)[1] ?? '');
    reader.onerror = () => reject(reader.error);
    reader.readAsDataURL(blob);
  });
}

/** A picture scaled down and saved as JPEG; the original when it cannot be. */
async function shrunk(file: File): Promise<Blob> {
  try {
    const bitmap = await createImageBitmap(file);
    const scale = Math.min(1, SHRUNK_EDGE / Math.max(bitmap.width, bitmap.height));
    const canvas = document.createElement('canvas');
    canvas.width = Math.round(bitmap.width * scale);
    canvas.height = Math.round(bitmap.height * scale);
    canvas.getContext('2d')?.drawImage(bitmap, 0, 0, canvas.width, canvas.height);
    const blob = await new Promise<Blob | null>((resolve) => canvas.toBlob(resolve, 'image/jpeg', 0.85));
    return blob ?? file;
  } catch {
    return file;
  }
}

async function attachmentFrom(file: File): Promise<ChatAttachment> {
  const isPhoto = file.type.startsWith('image/') && file.type !== 'image/gif';
  const blob = isPhoto && file.size > SHRINK_ABOVE_BYTES ? await shrunk(file) : file;
  const name = blob === file ? file.name : file.name.replace(/\.[^.]+$/, '') + '.jpg';
  return { name, mime: blob.type || file.type, data: await toBase64(blob) };
}

export function ChatPanel() {
  const {
    messages,
    loading,
    historyLoading,
    sendText,
    stopGeneration,
    clearChat,
    resolveInlineConfirm,
    capabilities,
  } = useWony();

  const [input, setInput] = useState('');
  const [files, setFiles] = useState<ChatAttachment[]>([]);
  const [dragging, setDragging] = useState(false);
  const fileInputRef = useRef<HTMLInputElement>(null);
  const [recording, setRecording] = useState(false);
  const [micWarning, setMicWarning] = useState<string | null>(null);
  const [appConfig, setAppConfig] = useState<AppConfig | null>(null);
  const micWarningTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  const bottomRef = useRef<HTMLDivElement>(null);
  const inputRef = useRef<HTMLTextAreaElement>(null);
  const mediaRecorderRef = useRef<MediaRecorder | null>(null);
  const audioChunksRef = useRef<Blob[]>([]);
  const audioContextRef = useRef<AudioContext | null>(null);
  const silenceRafRef = useRef<number | null>(null);

  useEffect(() => {
    fetchConfig().then(setAppConfig).catch(() => {});
  }, []);

  useEffect(() => {
    bottomRef.current?.scrollIntoView({ behavior: 'smooth' });
  }, [messages, loading]);

  // "What can you do?" always leads — a working feature's own example chip
  // is the kind of thing a new user wouldn't think to ask for otherwise.
  const suggestions = [
    WHAT_CAN_YOU_DO,
    ...(capabilities?.working.map((cap) => cap.example) ?? []),
  ].slice(0, 4);

  function send() {
    const text = input.trim();
    if ((!text && files.length === 0) || loading) return;
    setInput('');
    setFiles([]);
    if (inputRef.current) inputRef.current.style.height = 'auto';
    sendText(text, files);
  }

  async function attach(picked: File[]) {
    const room = MAX_FILES - files.length;
    if (picked.length > room) showMicWarning(`I can take ${MAX_FILES} files at a time.`);
    const added: ChatAttachment[] = [];
    for (const file of picked.slice(0, Math.max(room, 0))) {
      if (file.size > MAX_FILE_BYTES) {
        showMicWarning(`${file.name} is too big to attach (${MAX_FILE_BYTES / (1024 * 1024)} MB at most).`);
        continue;
      }
      added.push(await attachmentFrom(file));
    }
    if (added.length) setFiles((current) => [...current, ...added]);
  }

  function showMicWarning(message: string) {
    if (micWarningTimerRef.current) clearTimeout(micWarningTimerRef.current);
    setMicWarning(message);
    micWarningTimerRef.current = setTimeout(() => setMicWarning(null), 8000);
  }

  function stopRecording() {
    if (silenceRafRef.current !== null) {
      cancelAnimationFrame(silenceRafRef.current);
      silenceRafRef.current = null;
    }
    if (audioContextRef.current) {
      audioContextRef.current.close().catch(() => {});
      audioContextRef.current = null;
    }
    mediaRecorderRef.current?.stop();
  }

  async function toggleMic() {
    if (recording) {
      stopRecording();
      return;
    }
    try {
      fetch('/api/ack', { method: 'POST' }).catch(() => {});

      const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
      const mr = new MediaRecorder(stream);
      audioChunksRef.current = [];
      mr.ondataavailable = (e) => { if (e.data.size > 0) audioChunksRef.current.push(e.data); };
      mr.onstop = async () => {
        stream.getTracks().forEach((t) => t.stop());
        setRecording(false);
        const blob = new Blob(audioChunksRef.current, { type: mr.mimeType || 'audio/webm' });
        try {
          const { text, warning } = await transcribeAudio(blob);
          if (warning) showMicWarning(warning);
          if (text) sendText(text);
        } catch (e) {
          showMicWarning(e instanceof Error ? e.message : 'Voice input failed — try again.');
        }
      };
      mediaRecorderRef.current = mr;
      mr.start();
      setRecording(true);

      const SILENCE_THRESHOLD = 0.015;
      const SILENCE_MS = appConfig?.voice.stt.silence_ms ?? 1500;
      const MAX_RECORD_MS = (appConfig?.voice.stt.max_seconds ?? 12) * 1000;
      const MIN_RECORD_MS = Math.min(700, SILENCE_MS);
      const startedAt = Date.now();
      let silenceStart: number | null = null;

      const ctx = new AudioContext();
      audioContextRef.current = ctx;
      const source = ctx.createMediaStreamSource(stream);
      const analyser = ctx.createAnalyser();
      analyser.fftSize = 256;
      source.connect(analyser);
      const buf = new Float32Array(analyser.fftSize);

      function tick() {
        analyser.getFloatTimeDomainData(buf);
        const rms = Math.sqrt(buf.reduce((s, v) => s + v * v, 0) / buf.length);
        const elapsed = Date.now() - startedAt;

        if (elapsed >= MAX_RECORD_MS) {
          stopRecording();
          return;
        }
        if (elapsed > MIN_RECORD_MS) {
          if (rms < SILENCE_THRESHOLD) {
            if (silenceStart === null) silenceStart = Date.now();
            else if (Date.now() - silenceStart > SILENCE_MS) {
              stopRecording();
              return;
            }
          } else {
            silenceStart = null;
          }
        }
        silenceRafRef.current = requestAnimationFrame(tick);
      }
      silenceRafRef.current = requestAnimationFrame(tick);
    } catch {
      showMicWarning("Could not access the microphone — check the browser's mic permission.");
    }
  }

  function handleKey(e: React.KeyboardEvent<HTMLTextAreaElement>) {
    if (e.key === 'Enter' && !e.shiftKey) {
      e.preventDefault();
      send();
    }
  }

  const MAX_INPUT_HEIGHT = 120;
  function autoGrow(el: HTMLTextAreaElement) {
    el.style.height = 'auto';
    el.style.height = `${Math.min(el.scrollHeight, MAX_INPUT_HEIGHT)}px`;
  }

  return (
    <aside
      className="bg-surface border-l flex flex-col min-h-0 min-w-0"
      style={{ borderColor: dragging ? 'var(--color-accent)' : 'var(--color-pink-border)' }}
      onDragOver={(e) => {
        if (e.dataTransfer.types.includes('Files')) {
          e.preventDefault();
          setDragging(true);
        }
      }}
      onDragLeave={() => setDragging(false)}
      onDrop={(e) => {
        e.preventDefault();
        setDragging(false);
        void attach(Array.from(e.dataTransfer.files));
      }}
    >
      <div className="flex items-center justify-between px-5 pt-5 pb-3.5" style={{ borderBottom: '1px solid var(--color-divider)' }}>
        <span className="text-lg font-bold">Chat</span>
        <button onClick={clearChat} className="border-0 bg-transparent text-muted text-[13px] font-semibold">
          Clear
        </button>
      </div>

      <div className="flex-1 overflow-auto px-5 py-4.5 flex flex-col gap-3.5">
        {historyLoading && <span className="text-sm text-muted">Loading…</span>}

        {!historyLoading && messages.length === 0 && <WelcomeCard onExample={sendText} />}

        {messages.map((msg, idx) => (
          <MessageRow key={idx} msg={msg} index={idx} onResolve={resolveInlineConfirm} />
        ))}

        <div ref={bottomRef} />
      </div>

      <div className="px-4 pt-3 pb-4 flex flex-col gap-2.5" style={{ borderTop: '1px solid var(--color-divider)' }}>
        {micWarning && (
          <div className="text-xs text-red bg-pink-faint rounded-lg px-3 py-2">{micWarning}</div>
        )}
        <div className="flex gap-1.5 flex-wrap">
          {suggestions.map((s) => (
            <button
              key={s}
              onClick={() => sendText(s)}
              className="border rounded-full px-2.5 py-1.5 text-[13px] bg-surface"
              style={{ borderColor: 'var(--color-border)' }}
            >
              {s}
            </button>
          ))}
        </div>
        {files.length > 0 && (
          <div className="flex gap-1.5 flex-wrap">
            {files.map((file, i) => (
              <span
                key={`${file.name}-${i}`}
                className="flex items-center gap-1 border rounded-full pl-2.5 pr-1 py-1 text-[12px] bg-surface"
                style={{ borderColor: 'var(--color-border)' }}
              >
                {file.name}
                <button
                  onClick={() => setFiles((current) => current.filter((_, j) => j !== i))}
                  title="Remove"
                  className="border-0 bg-transparent text-muted flex items-center"
                >
                  <X size={12} />
                </button>
              </span>
            ))}
          </div>
        )}
        <div className="flex gap-2 items-end border rounded-xl py-1.5 pr-1.5 pl-3" style={{ borderColor: 'var(--color-border)' }}>
          <input
            ref={fileInputRef}
            type="file"
            multiple
            accept={ACCEPTED}
            hidden
            onChange={(e) => {
              void attach(Array.from(e.target.files ?? []));
              e.target.value = '';
            }}
          />
          <textarea
            ref={inputRef}
            value={input}
            onChange={(e) => {
              setInput(e.target.value);
              autoGrow(e.target);
            }}
            onKeyDown={handleKey}
            onPaste={(e) => {
              const pictures = Array.from(e.clipboardData.files).filter((f) => f.type.startsWith('image/'));
              if (pictures.length) {
                e.preventDefault();
                void attach(pictures);
              }
            }}
            placeholder="Message Wony"
            disabled={loading}
            rows={1}
            className="flex-1 min-w-0 border-0 outline-none text-[15px] bg-transparent resize-none py-1.5 leading-snug"
            style={{ maxHeight: MAX_INPUT_HEIGHT }}
          />
          <button
            onClick={() => fileInputRef.current?.click()}
            disabled={loading || files.length >= MAX_FILES}
            title="Attach a picture or document"
            className="border-0 w-9 h-9 rounded-[9px] disabled:opacity-40 shrink-0 flex items-center justify-center bg-transparent text-muted"
          >
            <Paperclip size={16} />
          </button>
          <button
            onClick={toggleMic}
            disabled={loading}
            title={recording ? 'Stop recording' : 'Record voice input'}
            className="border-0 w-9 h-9 rounded-[9px] text-xs font-bold disabled:opacity-40 shrink-0"
            style={{
              background: recording ? 'var(--color-accent)' : 'var(--color-teal-soft)',
              color: recording ? 'var(--color-on-accent)' : 'var(--color-teal)',
            }}
          >
            {recording ? '●' : 'MIC'}
          </button>
          {loading ? (
            <button
              onClick={stopGeneration}
              className="border-0 h-9 px-3.5 rounded-[9px] bg-accent text-on-accent text-sm font-semibold shrink-0"
            >
              Stop
            </button>
          ) : (
            <button
              onClick={send}
              disabled={!input.trim() && files.length === 0}
              className="border-0 h-9 px-3.5 rounded-[9px] bg-accent text-on-accent text-sm font-semibold disabled:opacity-40 shrink-0"
            >
              Send
            </button>
          )}
        </div>
      </div>
    </aside>
  );
}

function MessageRow({
  msg,
  index,
  onResolve,
}: {
  msg: ChatMessage;
  index: number;
  onResolve: (msgIndex: number, callIndex: number, call: ChatCall, ok: boolean) => void;
}) {
  if (msg.role === 'user') {
    return (
      <div className="self-end max-w-[85%] flex flex-col items-end gap-1">
        <div
          className="rounded-[14px_14px_4px_14px] px-3.5 py-2.5 text-sm leading-relaxed"
          style={{ background: 'var(--color-pink-soft)', color: '#4A1A17' }}
        >
          {msg.text}
        </div>
        <Stamp at={msg.at} />
      </div>
    );
  }

  const calls = msg.calls ?? [];
  const chips = calls.filter((c) => !c.needs_confirm);
  const confirmCalls = calls
    .map((c, i) => ({ call: c, index: i }))
    .filter(({ call }) => call.needs_confirm);

  return (
    <div className="flex flex-col gap-1.5">
      {msg.tag && (
        <span className="text-[11px] font-semibold uppercase tracking-[0.06em] text-red">{msg.tag}</span>
      )}
      {msg.streamKey && !msg.text && (
        <div
          className="self-start rounded-[14px_14px_14px_4px] px-3.5 py-3.5 flex gap-1"
          style={{ background: 'var(--color-page)' }}
          role="status"
          aria-label="Wony is thinking"
        >
          <span className="typing-dot" />
          <span className="typing-dot" />
          <span className="typing-dot" />
        </div>
      )}
      {msg.text && (
        <div
          className="self-start max-w-[90%] rounded-[14px_14px_14px_4px] px-3.5 py-2.5 text-sm leading-relaxed"
          style={{ background: 'var(--color-page)' }}
        >
          <Markdown text={msg.text} />
        </div>
      )}
      {chips.length > 0 && (
        <div className="flex gap-1 flex-wrap">
          {chips.map((c, i) => (
            <span key={i} className="font-mono text-[11px] text-teal bg-teal-soft rounded px-1.5 py-1">
              {signature(c.name, c.args)}
            </span>
          ))}
        </div>
      )}
      {confirmCalls.map(({ call, index: callIndex }) => (
        <ConfirmCard
          key={callIndex}
          call={call}
          outcome={msg.callOutcomes?.[callIndex]}
          inert={!!msg.fromHistory}
          onResolve={(ok) => onResolve(index, callIndex, call, ok)}
        />
      ))}
      <Stamp at={msg.at} />
    </div>
  );
}

/** "18 Dec, 14:32" — the year only when it is not this one. */
function formatStamp(iso: string): string {
  const at = new Date(iso);
  if (Number.isNaN(at.getTime())) return '';
  const thisYear = at.getFullYear() === new Date().getFullYear();
  return at.toLocaleString([], {
    day: 'numeric',
    month: 'short',
    ...(thisYear ? {} : { year: 'numeric' }),
    hour: '2-digit',
    minute: '2-digit',
  });
}

function Stamp({ at }: { at?: string }) {
  const label = at ? formatStamp(at) : '';
  if (!label) return null;
  return <span className="text-[11px] text-muted">{label}</span>;
}

function ConfirmCard({
  call,
  outcome,
  inert,
  onResolve,
}: {
  call: ChatCall;
  outcome?: 'confirmed' | 'cancelled';
  inert: boolean;
  onResolve: (ok: boolean) => void;
}) {
  const args = readableArgs(call.args);
  return (
    <div className="border-[1.5px] rounded-xl p-3 flex flex-col gap-2.5" style={{ borderColor: 'var(--color-accent)' }}>
      <span className="text-sm font-semibold">Allow Wony to {humanize(call.name)}?</span>
      {args && <span className="text-[13px] text-muted">{args}</span>}
      <span className="font-mono text-[11px] text-muted">{signature(call.name, call.args)}</span>
      {inert ? (
        <span className="text-[13px] text-muted">Needed confirmation</span>
      ) : outcome ? (
        <>
          <span className="text-[13px] text-muted">{outcome === 'confirmed' ? 'Confirmed · done' : 'Cancelled'}</span>
          {/* What the call answered (a smarter AI's reply, say) would otherwise never be seen. */}
          {outcome === 'confirmed' && call.result && (
            <div className="text-sm leading-relaxed">
              <Markdown text={call.result} />
            </div>
          )}
        </>
      ) : (
        <div className="flex gap-2">
          <button
            onClick={() => onResolve(true)}
            className="border-0 bg-accent text-on-accent rounded-[9px] px-3.5 py-1.5 text-[13px] font-semibold"
          >
            Confirm
          </button>
          <button
            onClick={() => onResolve(false)}
            className="border-0 bg-teal-soft text-teal rounded-[9px] px-3.5 py-1.5 text-[13px] font-semibold"
          >
            Cancel
          </button>
        </div>
      )}
    </div>
  );
}
