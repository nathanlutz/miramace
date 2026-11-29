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

export default function App() {
  const [health, setHealth] = useState<Health>("checking");
  const [models, setModels] = useState<ModelOption[]>([]);
  const [model, setModel] = useState<string>("");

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
          <CasePlaceholder />
          <SystemStatus health={health} model={model} />
        </aside>
        <AskClaude model={model} />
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

function CasePlaceholder() {
  return (
    <Card title="Cases">
      <div className="flex flex-col items-center gap-2 py-6 text-center">
        <div className="grid h-10 w-10 place-items-center rounded-full bg-slate-100 text-slate-400">
          <svg viewBox="0 0 24 24" className="h-5 w-5" fill="none" stroke="currentColor" strokeWidth={2}>
            <path d="M9 12h6M9 16h6M7 3h10a2 2 0 0 1 2 2v14a2 2 0 0 1-2 2H7a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2Z" />
          </svg>
        </div>
        <p className="text-sm font-medium text-slate-700">No cases yet</p>
        <p className="text-xs text-slate-500">Case workflows will appear here once they’re wired up.</p>
      </div>
    </Card>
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
