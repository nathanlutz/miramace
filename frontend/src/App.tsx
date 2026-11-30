import { useEffect, useState, type FormEvent, type ReactNode } from "react";

type Health = "checking" | "up" | "down";

type Exchange = {
  prompt: string;
  reply?: string;
  model?: string;
  error?: string;
  ms?: number;
};

type ModelOption = { id: string; name: string };

type OrderStatus = "verbal_only" | "requested" | "signed";

type Case = {
  id: string;
  patient: { name: string; age: number; insurance: string; phone: string | null; address: string | null };
  equipment: { description: string; hcpcs_code: string };
  pcp: { name: string; practice: string; phone: string };
  order_status: OrderStatus;
  timeline: TimelineEvent[];
  tasks: Task[];
  calls: Call[];
  now: string;
};

type Actor = "system" | "ai" | "advocate";

type TimelineEvent = { at: string; actor: Actor; text: string; call: number | null };

type Turn = { speaker: "us" | "them"; text: string };

type Call = { at: string; party: string; transcript: Turn[] };

type TaskKind = "request_order" | "check_order";

type Task = { due: string; kind: TaskKind };

const TASK_LABEL: Record<TaskKind, string> = {
  request_order: "Request the written order from the PCP",
  check_order: "Check whether the order is signed",
};

const CASE_ID = "eleanor";

export default function App() {
  const [health, setHealth] = useState<Health>("checking");
  const [models, setModels] = useState<ModelOption[]>([]);
  const [model, setModel] = useState<string>("");
  const [caseData, setCaseData] = useState<Case | null>(null);
  const [caseError, setCaseError] = useState<string | null>(null);

  useEffect(() => {
    if (health !== "up" || caseData) return;
    fetch(`/api/cases/${CASE_ID}`)
      .then((r) => (r.ok ? r.json() : Promise.reject(new Error(`${r.status}`))))
      .then((c: Case) => {
        setCaseData(c);
        setCaseError(null);
      })
      .catch((e) => setCaseError(String(e)));
  }, [health, caseData]);

  async function resetCase() {
    const r = await fetch(`/api/cases/${CASE_ID}/reset`, { method: "POST" });
    if (r.ok) setCaseData(await r.json());
  }

  async function advanceClock(hours: number) {
    const r = await fetch(`/api/cases/${CASE_ID}/advance`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ hours }),
    });
    if (r.ok) setCaseData(await r.json());
  }

  async function addNote(text: string): Promise<boolean> {
    const r = await fetch(`/api/cases/${CASE_ID}/notes`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ text }),
    });
    if (r.ok) setCaseData(await r.json());
    return r.ok;
  }

  useEffect(() => {
    if (health !== "up" || models.length) return;
    fetch("/api/models")
      .then((r) => r.json())
      .then((data: { default: string; models: ModelOption[] }) => {
        setModels(data.models);
        setModel((current) => current || data.default);
      })
      .catch(() => {});
  }, [health, models.length]);

  useEffect(() => {
    let cancelled = false;
    const check = () =>
      fetch("/api/health")
        .then((r) => (r.ok ? "up" : "down"))
        .catch(() => "down" as const)
        .then((h) => !cancelled && setHealth(h));
    check();
    const id = setInterval(check, 5000);
    return () => {
      cancelled = true;
      clearInterval(id);
    };
  }, []);

  return (
    <div className="min-h-screen">
      <Header health={health} models={models} model={model} onModelChange={setModel} />
      <main className="mx-auto grid max-w-6xl gap-6 px-4 py-8 sm:px-6 lg:grid-cols-[320px_1fr]">
        <aside className="space-y-6">
          <CaseCard caseData={caseData} error={caseError} onReset={resetCase} />
          <ClockCard caseData={caseData} onAdvance={advanceClock} />
          <SystemStatus health={health} model={model} />
        </aside>
        <div className="min-w-0 space-y-6">
          <Timeline caseData={caseData} onAddNote={addNote} />
          <AskClaude model={model} />
        </div>
      </main>
    </div>
  );
}

function Header({
  health,
  models,
  model,
  onModelChange,
}: {
  health: Health;
  models: ModelOption[];
  model: string;
  onModelChange: (id: string) => void;
}) {
  return (
    <header className="border-b border-slate-200 bg-white/80 backdrop-blur">
      <div className="mx-auto flex max-w-6xl flex-wrap items-center justify-between gap-3 px-4 py-4 sm:px-6">
        <div className="flex items-center gap-3">
          <div className="grid h-9 w-9 place-items-center rounded-lg bg-teal-600 text-white shadow-sm">
            <svg viewBox="0 0 24 24" className="h-5 w-5" fill="none" stroke="currentColor" strokeWidth={2}>
              <circle cx="12" cy="5" r="2" />
              <path d="M10 22a6 6 0 1 1 6-9M12 9v5h5l2 5" strokeLinecap="round" strokeLinejoin="round" />
            </svg>
          </div>
          <div>
            <h1 className="text-[15px] font-semibold leading-tight">DME Coordinator</h1>
            <p className="text-xs text-slate-500">Automated equipment case management</p>
          </div>
        </div>
        <div className="flex items-center gap-3">
          <ModelPicker models={models} value={model} onChange={onModelChange} />
          <StatusPill health={health} />
        </div>
      </div>
    </header>
  );
}

function ModelPicker({
  models,
  value,
  onChange,
}: {
  models: ModelOption[];
  value: string;
  onChange: (id: string) => void;
}) {
  if (!models.length) return null;
  return (
    <div role="radiogroup" aria-label="Model" className="inline-flex rounded-lg bg-slate-100 p-0.5 ring-1 ring-slate-200">
      {models.map((m) => {
        const active = m.id === value;
        return (
          <button
            key={m.id}
            role="radio"
            aria-checked={active}
            onClick={() => onChange(m.id)}
            className={`rounded-md px-3 py-1 text-xs font-medium transition ${
              active ? "bg-white text-teal-700 shadow-sm ring-1 ring-slate-200" : "text-slate-500 hover:text-slate-800"
            }`}
          >
            {m.name}
          </button>
        );
      })}
    </div>
  );
}

function StatusPill({ health }: { health: Health }) {
  const styles = {
    checking: "bg-slate-100 text-slate-600 ring-slate-200",
    up: "bg-emerald-50 text-emerald-700 ring-emerald-200",
    down: "bg-rose-50 text-rose-700 ring-rose-200",
  }[health];
  const dot = { checking: "bg-slate-400", up: "bg-emerald-500", down: "bg-rose-500" }[health];
  const label = { checking: "Connecting…", up: "Backend online", down: "Backend offline" }[health];
  return (
    <span className={`inline-flex items-center gap-2 rounded-full px-3 py-1 text-xs font-medium ring-1 ${styles}`}>
      <span className="relative flex h-2 w-2">
        {health === "up" && <span className={`absolute inline-flex h-full w-full animate-ping rounded-full opacity-60 ${dot}`} />}
        <span className={`relative inline-flex h-2 w-2 rounded-full ${dot}`} />
      </span>
      {label}
    </span>
  );
}

function Card({ title, children, className = "" }: { title: string; children: ReactNode; className?: string }) {
  return (
    <section className={`rounded-xl border border-slate-200 bg-white shadow-sm ${className}`}>
      <h2 className="border-b border-slate-100 px-5 py-3 text-xs font-semibold uppercase tracking-wider text-slate-500">
        {title}
      </h2>
      <div className="p-5">{children}</div>
    </section>
  );
}

const ORDER_STATUS: Record<OrderStatus, { label: string; style: string }> = {
  verbal_only: { label: "Verbal only", style: "bg-amber-50 text-amber-700 ring-amber-200" },
  requested: { label: "Requested", style: "bg-sky-50 text-sky-700 ring-sky-200" },
  signed: { label: "Signed", style: "bg-emerald-50 text-emerald-700 ring-emerald-200" },
};

function CaseCard({
  caseData: c,
  error,
  onReset,
}: {
  caseData: Case | null;
  error: string | null;
  onReset: () => void;
}) {
  if (!c) {
    return (
      <Card title="Case">
        {error ? (
          <p className="text-sm text-rose-600">Couldn’t load case: {error}</p>
        ) : (
          <div className="animate-pulse space-y-3">
            <div className="h-4 w-2/3 rounded bg-slate-200" />
            <div className="h-3 w-1/2 rounded bg-slate-100" />
            <div className="h-3 w-3/4 rounded bg-slate-100" />
          </div>
        )}
      </Card>
    );
  }

  const status = ORDER_STATUS[c.order_status];
  const initials = c.patient.name
    .split(" ")
    .map((p) => p[0])
    .join("");

  return (
    <Card title="Case">
      <div className="flex items-start gap-3">
        <div className="grid h-10 w-10 shrink-0 place-items-center rounded-full bg-teal-50 text-sm font-semibold text-teal-700 ring-1 ring-teal-100">
          {initials}
        </div>
        <div className="min-w-0">
          <p className="font-semibold leading-tight text-slate-900">{c.patient.name}</p>
          <p className="text-xs text-slate-500">
            {c.patient.age} · {c.patient.insurance}
          </p>
        </div>
      </div>

      <dl className="mt-5 space-y-4 text-sm">
        <Field label="Equipment">
          {c.equipment.description}{" "}
          <span className="ml-1 rounded bg-slate-100 px-1.5 py-0.5 font-mono text-[11px] text-slate-600">
            {c.equipment.hcpcs_code}
          </span>
        </Field>
        <Field label="Physician">
          {c.pcp.name}
          <span className="block text-xs text-slate-500">
            {c.pcp.practice} · {c.pcp.phone}
          </span>
        </Field>
        <Field label="Written order">
          <span className={`inline-flex rounded-full px-2 py-0.5 text-xs font-medium ring-1 ${status.style}`}>
            {status.label}
          </span>
        </Field>
        <Field label="Patient address">
          {c.patient.address ?? (
            <span className="inline-flex items-center gap-1.5 text-xs font-medium text-amber-700">
              <svg viewBox="0 0 24 24" className="h-3.5 w-3.5" fill="none" stroke="currentColor" strokeWidth={2.2}>
                <path d="M12 9v4m0 4h.01M10.3 3.9 1.8 18a2 2 0 0 0 1.7 3h17a2 2 0 0 0 1.7-3L13.7 3.9a2 2 0 0 0-3.4 0Z" />
              </svg>
              Missing from intake
            </span>
          )}
        </Field>
      </dl>

      <div className="mt-5 flex justify-end border-t border-slate-100 pt-4">
        <button
          onClick={onReset}
          className="rounded-md px-2.5 py-1 text-xs font-medium text-slate-500 ring-1 ring-slate-200 transition hover:bg-slate-50 hover:text-slate-800"
        >
          Reset case
        </button>
      </div>
    </Card>
  );
}

function Field({ label, children }: { label: string; children: ReactNode }) {
  return (
    <div>
      <dt className="mb-1 text-[11px] font-medium uppercase tracking-wider text-slate-400">{label}</dt>
      <dd className="text-slate-800">{children}</dd>
    </div>
  );
}

function SystemStatus({ health, model }: { health: Health; model: string }) {
  const rows: [string, string][] = [
    ["API", health === "up" ? "Connected" : health === "down" ? "Unreachable" : "…"],
    ["Model", model || "…"],
    ["Endpoint", "localhost:8000"],
  ];
  return (
    <Card title="System">
      <dl className="space-y-3 text-sm">
        {rows.map(([k, v]) => (
          <div key={k} className="flex justify-between gap-4">
            <dt className="text-slate-500">{k}</dt>
            <dd className="font-mono text-xs text-slate-800">{v}</dd>
          </div>
        ))}
      </dl>
    </Card>
  );
}

function AskClaude({ model }: { model: string }) {
  const [prompt, setPrompt] = useState("");
  const [busy, setBusy] = useState(false);
  const [history, setHistory] = useState<Exchange[]>([]);

  async function submit(e: FormEvent) {
    e.preventDefault();
    const text = prompt.trim();
    if (!text || busy) return;
    setBusy(true);
    setPrompt("");
    const started = performance.now();
    let entry: Exchange = { prompt: text };
    try {
      const res = await fetch("/api/ask", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ prompt: text, model: model || undefined }),
      });
      if (!res.ok) throw new Error(`${res.status} ${res.statusText}`);
      const data = await res.json();
      entry = { ...entry, reply: data.reply, model: data.model };
    } catch (err) {
      entry = { ...entry, error: err instanceof Error ? err.message : String(err) };
    }
    entry.ms = Math.round(performance.now() - started);
    setHistory((h) => [entry, ...h]);
    setBusy(false);
  }

  return (
    <Card title="Ask Claude" className="flex flex-col">
      <p className="mb-4 text-sm text-slate-600">
        A round-trip test: your prompt goes to the Python backend, which calls Claude and returns the reply.
      </p>
      <form onSubmit={submit} className="flex gap-2">
        <input
          value={prompt}
          onChange={(e) => setPrompt(e.target.value)}
          placeholder="e.g. What does Medicare Part B cover for wheelchairs?"
          className="flex-1 rounded-lg border border-slate-300 bg-white px-3.5 py-2.5 text-sm shadow-sm outline-none transition placeholder:text-slate-400 focus:border-teal-500 focus:ring-4 focus:ring-teal-500/15"
        />
        <button
          type="submit"
          disabled={busy || !prompt.trim()}
          className="inline-flex items-center gap-2 rounded-lg bg-teal-600 px-4 py-2.5 text-sm font-medium text-white shadow-sm transition hover:bg-teal-700 disabled:cursor-not-allowed disabled:opacity-50"
        >
          {busy && <span className="h-3.5 w-3.5 animate-spin rounded-full border-2 border-white/40 border-t-white" />}
          {busy ? "Thinking" : "Send"}
        </button>
      </form>

      <div className="mt-6 space-y-4">
        {history.length === 0 && !busy && (
          <div className="rounded-lg border border-dashed border-slate-200 py-10 text-center text-sm text-slate-400">
            Responses will show up here.
          </div>
        )}
        {busy && (
          <div className="animate-pulse space-y-2 rounded-lg bg-slate-50 p-4">
            <div className="h-3 w-3/4 rounded bg-slate-200" />
            <div className="h-3 w-1/2 rounded bg-slate-200" />
          </div>
        )}
        {history.map((x, i) => (
          <article key={history.length - i} className="overflow-hidden rounded-lg border border-slate-200">
            <div className="bg-slate-50 px-4 py-2.5 text-sm font-medium text-slate-700">{x.prompt}</div>
            <div className="px-4 py-3 text-sm leading-relaxed whitespace-pre-wrap text-slate-800">
              {x.error ? <span className="text-rose-600">Request failed: {x.error}</span> : x.reply}
            </div>
            <div className="flex gap-3 border-t border-slate-100 px-4 py-2 font-mono text-[11px] text-slate-400">
              {x.model && <span>{x.model}</span>}
              <span>{x.ms} ms</span>
            </div>
          </article>
        ))}
      </div>
    </Card>
  );
}

const ACTOR: Record<Actor, { label: string; ring: string; chip: string; icon: ReactNode }> = {
  system: {
    label: "System",
    ring: "bg-slate-100 text-slate-600 ring-slate-200",
    chip: "bg-slate-100 text-slate-600",
    icon: (
      <path d="M12 15a3 3 0 1 0 0-6 3 3 0 0 0 0 6Zm7.4-3a7.4 7.4 0 0 0-.1-1.2l2-1.6-2-3.4-2.4 1a7.6 7.6 0 0 0-2-1.2L14.5 3h-4l-.4 2.6a7.6 7.6 0 0 0-2 1.2l-2.4-1-2 3.4 2 1.6a7.4 7.4 0 0 0 0 2.4l-2 1.6 2 3.4 2.4-1a7.6 7.6 0 0 0 2 1.2l.4 2.6h4l.4-2.6a7.6 7.6 0 0 0 2-1.2l2.4 1 2-3.4-2-1.6c.1-.4.1-.8.1-1.2Z" />
    ),
  },
  ai: {
    label: "AI",
    ring: "bg-violet-50 text-violet-600 ring-violet-200",
    chip: "bg-violet-50 text-violet-700",
    icon: <path d="M12 3l1.9 5.1L19 10l-5.1 1.9L12 17l-1.9-5.1L5 10l5.1-1.9L12 3Zm6 12 .9 2.1L21 18l-2.1.9L18 21l-.9-2.1L15 18l2.1-.9L18 15Z" />,
  },
  advocate: {
    label: "Advocate",
    ring: "bg-teal-50 text-teal-700 ring-teal-200",
    chip: "bg-teal-50 text-teal-700",
    icon: <path d="M12 12a4 4 0 1 0 0-8 4 4 0 0 0 0 8Zm-7 8a7 7 0 0 1 14 0" />,
  },
};

const TZ = "America/Chicago";

// Calendar date in Chicago, as YYYY-MM-DD, so day boundaries match local midnight.
function chicagoDate(iso: string): string {
  return new Intl.DateTimeFormat("en-CA", { timeZone: TZ, year: "numeric", month: "2-digit", day: "2-digit" }).format(
    new Date(iso),
  );
}

// Day 1 is the day the case opened.
function dayNumber(iso: string, startIso: string): number {
  const ms = Date.parse(chicagoDate(iso)) - Date.parse(chicagoDate(startIso));
  return Math.round(ms / 86_400_000) + 1;
}

function formatSimTime(iso: string): string {
  return new Intl.DateTimeFormat("en-US", { timeZone: TZ, weekday: "short", hour: "numeric", minute: "2-digit" }).format(
    new Date(iso),
  );
}

function formatSimDate(iso: string): string {
  return new Intl.DateTimeFormat("en-US", { timeZone: TZ, weekday: "long", month: "short", day: "numeric" }).format(
    new Date(iso),
  );
}

function Timeline({
  caseData,
  onAddNote,
}: {
  caseData: Case | null;
  onAddNote: (text: string) => Promise<boolean>;
}) {
  const [draft, setDraft] = useState("");
  const [saving, setSaving] = useState(false);

  async function submit(e: FormEvent) {
    e.preventDefault();
    const text = draft.trim();
    if (!text || saving) return;
    setSaving(true);
    if (await onAddNote(text)) setDraft("");
    setSaving(false);
  }

  const events = caseData?.timeline ?? [];

  return (
    <Card title={`Timeline${events.length ? ` · ${events.length}` : ""}`}>
      {!caseData ? (
        <div className="animate-pulse space-y-4">
          {[0, 1].map((i) => (
            <div key={i} className="flex gap-3">
              <div className="h-7 w-7 rounded-full bg-slate-200" />
              <div className="flex-1 space-y-2 pt-1">
                <div className="h-3 w-1/4 rounded bg-slate-200" />
                <div className="h-3 w-2/3 rounded bg-slate-100" />
              </div>
            </div>
          ))}
        </div>
      ) : events.length === 0 ? (
        <p className="py-6 text-center text-sm text-slate-400">Nothing has happened on this case yet.</p>
      ) : (
        <ol className="relative">
          {events.map((ev, i) => {
            const a = ACTOR[ev.actor];
            const last = i === events.length - 1;
            return (
              <li key={`${ev.at}-${i}`} className="relative flex gap-3 pb-5 last:pb-0">
                {!last && <span className="absolute top-8 bottom-0 left-3.5 w-px bg-slate-200" aria-hidden />}
                <span className={`relative z-10 grid h-7 w-7 shrink-0 place-items-center rounded-full ring-1 ${a.ring}`}>
                  <svg viewBox="0 0 24 24" className="h-3.5 w-3.5" fill="none" stroke="currentColor" strokeWidth={2} strokeLinecap="round" strokeLinejoin="round">
                    {a.icon}
                  </svg>
                </span>
                <div className="min-w-0 flex-1 pt-0.5">
                  <div className="flex flex-wrap items-center gap-2">
                    <span className={`rounded px-1.5 py-px text-[10px] font-semibold uppercase tracking-wider ${a.chip}`}>
                      {a.label}
                    </span>
                    <time className="text-xs text-slate-400" dateTime={ev.at}>
                      Day {dayNumber(ev.at, events[0].at)} · {formatSimTime(ev.at)}
                    </time>
                  </div>
                  <p className="mt-1 text-sm leading-relaxed text-slate-800">{ev.text}</p>
                  {ev.call !== null && caseData.calls[ev.call] && <CallTranscript call={caseData.calls[ev.call]} />}
                </div>
              </li>
            );
          })}
        </ol>
      )}

      <form onSubmit={submit} className="mt-6 flex gap-2 border-t border-slate-100 pt-4">
        <input
          value={draft}
          onChange={(e) => setDraft(e.target.value)}
          disabled={!caseData}
          placeholder="Add a note to the timeline…"
          className="min-w-0 flex-1 rounded-lg border border-slate-300 bg-white px-3.5 py-2 text-sm shadow-sm outline-none transition placeholder:text-slate-400 focus:border-teal-500 focus:ring-4 focus:ring-teal-500/15 disabled:bg-slate-50"
        />
        <button
          type="submit"
          disabled={!draft.trim() || saving || !caseData}
          className="rounded-lg bg-slate-900 px-4 py-2 text-sm font-medium text-white shadow-sm transition hover:bg-slate-700 disabled:cursor-not-allowed disabled:opacity-40"
        >
          {saving ? "Adding…" : "Add note"}
        </button>
      </form>
    </Card>
  );
}

function ClockCard({ caseData, onAdvance }: { caseData: Case | null; onAdvance: (hours: number) => Promise<void> }) {
  const [busy, setBusy] = useState(false);

  async function step(hours: number) {
    setBusy(true);
    await onAdvance(hours);
    setBusy(false);
  }

  const start = caseData?.timeline[0]?.at ?? caseData?.now;

  return (
    <Card title="Clock">
      {!caseData || !start ? (
        <div className="h-14 animate-pulse rounded-lg bg-slate-100" />
      ) : (
        <>
          <div className="flex items-baseline justify-between gap-3">
            <div>
              <p className="text-[11px] font-medium uppercase tracking-wider text-slate-400">Simulated time</p>
              <p className="mt-0.5 text-2xl font-semibold tabular-nums text-slate-900">
                Day {dayNumber(caseData.now, start)}
              </p>
            </div>
            <div className="text-right">
              <p className="text-sm font-medium text-slate-700">{formatSimDate(caseData.now)}</p>
              <p className="text-xs tabular-nums text-slate-500">
                {new Intl.DateTimeFormat("en-US", { timeZone: TZ, hour: "numeric", minute: "2-digit", timeZoneName: "short" }).format(
                  new Date(caseData.now),
                )}
              </p>
            </div>
          </div>
          <div className="mt-4 grid grid-cols-3 gap-2">
            {[
              { label: "+1 hour", hours: 1 },
              { label: "+1 day", hours: 24 },
              { label: "+1 week", hours: 168 },
            ].map((b) => (
              <button
                key={b.hours}
                onClick={() => step(b.hours)}
                disabled={busy}
                className="rounded-lg border border-slate-200 bg-white px-3 py-2 text-sm font-medium text-slate-700 shadow-sm transition hover:border-teal-300 hover:bg-teal-50 hover:text-teal-800 disabled:cursor-wait disabled:opacity-60"
              >
                {busy ? "Working…" : b.label}
              </button>
            ))}
          </div>
          <UpNext tasks={caseData.tasks} now={caseData.now} start={start} />
        </>
      )}
    </Card>
  );
}

function untilLabel(dueIso: string, nowIso: string): string {
  const hours = Math.round((Date.parse(dueIso) - Date.parse(nowIso)) / 3_600_000);
  if (hours <= 0) return "due now";
  if (hours < 24) return `in ${hours}h`;
  const days = Math.round(hours / 24);
  return `in ${days} day${days === 1 ? "" : "s"}`;
}

function UpNext({ tasks, now, start }: { tasks: Task[]; now: string; start: string }) {
  const sorted = [...tasks].sort((a, b) => Date.parse(a.due) - Date.parse(b.due));
  return (
    <div className="mt-5 border-t border-slate-100 pt-4">
      <p className="mb-2 text-[11px] font-medium uppercase tracking-wider text-slate-400">Up next</p>
      {sorted.length === 0 ? (
        <p className="text-xs text-slate-400">Nothing scheduled.</p>
      ) : (
        <ul className="space-y-2">
          {sorted.map((t, i) => (
            <li key={`${t.kind}-${t.due}-${i}`} className="flex items-start gap-2.5">
              <span className="mt-1.5 h-1.5 w-1.5 shrink-0 rounded-full bg-teal-500" />
              <div className="min-w-0 flex-1">
                <p className="text-sm leading-snug text-slate-700">{TASK_LABEL[t.kind] ?? t.kind}</p>
                <p className="text-xs text-slate-400">
                  Day {dayNumber(t.due, start)} · {formatSimTime(t.due)}
                  <span className="ml-1.5 rounded bg-slate-100 px-1.5 py-px font-medium text-slate-500">
                    {untilLabel(t.due, now)}
                  </span>
                </p>
              </div>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}

function CallTranscript({ call }: { call: Call }) {
  const [open, setOpen] = useState(false);
  return (
    <div className="mt-2">
      <button
        onClick={() => setOpen((o) => !o)}
        className="inline-flex items-center gap-1.5 rounded-md bg-violet-50 px-2 py-1 text-xs font-medium text-violet-700 ring-1 ring-violet-100 transition hover:bg-violet-100"
      >
        <svg viewBox="0 0 24 24" className="h-3.5 w-3.5" fill="none" stroke="currentColor" strokeWidth={2} strokeLinecap="round" strokeLinejoin="round">
          <path d="M22 16.9v3a2 2 0 0 1-2.2 2 19.8 19.8 0 0 1-8.6-3.1 19.5 19.5 0 0 1-6-6A19.8 19.8 0 0 1 2.1 4.2 2 2 0 0 1 4.1 2h3a2 2 0 0 1 2 1.7c.1.9.4 1.8.7 2.7a2 2 0 0 1-.5 2.1L8 9.8a16 16 0 0 0 6 6l1.3-1.3a2 2 0 0 1 2.1-.5c.9.3 1.8.6 2.7.7a2 2 0 0 1 1.7 2Z" />
        </svg>
        {open ? "Hide transcript" : `View transcript · ${call.transcript.length} turns`}
      </button>
      {open && (
        <div className="mt-3 space-y-2 rounded-lg border border-slate-200 bg-slate-50/60 p-3">
          {call.transcript.map((t, i) => {
            const us = t.speaker === "us";
            return (
              <div key={i} className={`flex ${us ? "justify-end" : "justify-start"}`}>
                <div
                  className={`max-w-[85%] rounded-2xl px-3 py-2 text-[13px] leading-relaxed shadow-sm ${
                    us ? "rounded-br-sm bg-violet-600 text-white" : "rounded-bl-sm bg-white text-slate-800 ring-1 ring-slate-200"
                  }`}
                >
                  <p className={`mb-0.5 text-[10px] font-semibold uppercase tracking-wider ${us ? "text-violet-200" : "text-slate-400"}`}>
                    {us ? "Our caller (AI)" : "Them (simulated)"}
                  </p>
                  {t.text}
                </div>
              </div>
            );
          })}
        </div>
      )}
    </div>
  );
}
