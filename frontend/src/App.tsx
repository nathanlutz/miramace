import { useEffect, useRef, useState, type FormEvent, type ReactNode } from "react";

type Health = "checking" | "up" | "down";

type ModelOption = { id: string; name: string };

type OrderStatus = "verbal_only" | "requested" | "needs_correction" | "signed";

type Scenario = "as_written" | "hard_to_reach";

const SCENARIOS: Record<Scenario, { label: string; hint: string }> = {
  as_written: { label: "As written", hint: "Every failure mode from the take-home; the system recovers from all of them." },
  hard_to_reach: {
    label: "Eleanor is hard to reach",
    hint: "She misses the first 3 calls, so a care advocate has to step in. Resolve it and the system carries on.",
  },
};

type Case = {
  id: string;
  scenario: Scenario;
  patient: {
    name: string;
    age: number;
    insurance: string;
    phone: string | null;
    address: string | null;
    medicare_number: string | null;
  };
  equipment: { description: string; hcpcs_code: string };
  pcp: { name: string; practice: string; phone: string };
  order_status: OrderStatus;
  order_code: string | null;
  patient_status: PatientStatus;
  delivery_preference: string | null;
  cost_estimate: { approved_amount: string; deductible_remaining: string; patient_share: string } | null;
  escalations: Escalation[];
  chosen_supplier: string | null;
  delivery_status: DeliveryStatus;
  delivery_date: string | null;
  timeline: TimelineEvent[];
  tasks: Task[];
  calls: Call[];
  suppliers: Supplier[];
  now: string;
};

type Actor = "system" | "ai" | "advocate";

type Escalation = {
  at: string;
  reason: string;
  resume: TaskKind | null;
  resolved_at: string | null;
  resolution: string | null;
};

type TimelineEvent = { at: string; actor: Actor; text: string; call: number | null };

type Turn = { speaker: "us" | "them"; text: string };

type Call = { at: string; party: string; transcript: Turn[] };

type SupplierStatus = "not_called" | "no_answer" | "cannot_serve" | "can_serve" | "unclear" | "call_back" | "dropped" | "cancelled";

type Supplier = { id: string; name: string; phone: string; address: string; status: SupplierStatus; note: string | null };

type PatientStatus = "not_contacted" | "no_answer" | "agreed" | "declined" | "unclear";

const PATIENT_STATUS: Record<PatientStatus, { label: string; style: string }> = {
  not_contacted: { label: "Not contacted yet", style: "bg-slate-50 text-slate-600 ring-slate-200" },
  no_answer: { label: "No answer", style: "bg-amber-50 text-amber-700 ring-amber-200" },
  agreed: { label: "Agreed to plan", style: "bg-emerald-50 text-emerald-700 ring-emerald-200" },
  declined: { label: "Declined", style: "bg-rose-50 text-rose-700 ring-rose-200" },
  unclear: { label: "Unsure", style: "bg-violet-50 text-violet-700 ring-violet-200" },
};

type DeliveryStatus = "not_started" | "booked" | "order_sent" | "confirmed" | "delivered";

const DELIVERY_STATUS: Record<DeliveryStatus, { label: string; style: string }> = {
  not_started: { label: "Not booked yet", style: "bg-slate-50 text-slate-600 ring-slate-200" },
  booked: { label: "Booked", style: "bg-sky-50 text-sky-700 ring-sky-200" },
  order_sent: { label: "Order faxed to supplier", style: "bg-sky-50 text-sky-700 ring-sky-200" },
  confirmed: { label: "Confirmed", style: "bg-emerald-50 text-emerald-700 ring-emerald-200" },
  delivered: { label: "Delivered", style: "bg-emerald-600 text-white ring-emerald-600" },
};

type TaskKind =
  | "request_order"
  | "check_order"
  | "call_next_supplier"
  | "call_patient"
  | "book_delivery"
  | "send_order"
  | "confirm_with_supplier"
  | "update_patient"
  | "reschedule_delivery"
  | "check_delivered"
  | "cancel_with_supplier";

type Task = { due: string; kind: TaskKind };

const TASK_LABEL: Record<TaskKind, string> = {
  request_order: "Request the written order from the PCP",
  check_order: "Check whether the order is signed",
  call_next_supplier: "Call the next supplier",
  call_patient: "Call Eleanor with the plan",
  book_delivery: "Book delivery with the supplier",
  send_order: "Have the PCP fax the order to the supplier",
  confirm_with_supplier: "Check the supplier has the order",
  update_patient: "Confirm the delivery with Eleanor",
  reschedule_delivery: "Ask the supplier to move the date",
  check_delivered: "Check the wheelchair arrived",
  cancel_with_supplier: "Cancel the order with a dropped supplier",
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

  // The picker sets the model the backend uses for every Claude call.
  async function chooseModel(id: string) {
    const r = await fetch("/api/model", {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ model: id }),
    });
    if (r.ok) setModel((await r.json()).current);
  }

  // What the case is busy doing right now (calls can take a while), or null.
  const [working, setWorking] = useState<string | null>(null);
  const [actionError, setActionError] = useState<string | null>(null);

  async function runCaseAction(label: string, path: string, body?: unknown) {
    if (working) return;
    setWorking(label);
    setActionError(null);
    try {
      const r = await fetch(`/api/cases/${CASE_ID}/${path}`, {
        method: "POST",
        headers: body ? { "Content-Type": "application/json" } : undefined,
        body: body ? JSON.stringify(body) : undefined,
      });
      if (!r.ok) throw new Error(`${r.status} ${r.statusText}`);
      setCaseData(await r.json());
    } catch (e) {
      setActionError(`${label} failed: ${e instanceof Error ? e.message : String(e)}`);
    } finally {
      setWorking(null);
    }
  }

  const resetCase = (scenario: Scenario) => runCaseAction("Resetting the case", "reset", { scenario });
  const resolveEscalation = (index: number, note: string) =>
    runCaseAction("Resolving the escalation", `escalations/${index}/resolve`, { note });
  const advanceClock = (hours: number) =>
    runCaseAction(`Advancing ${hours >= 24 ? `${hours / 24} day${hours === 24 ? "" : "s"}` : `${hours} hour`}`, "advance", {
      hours,
    });

  // "Run until done": take one step at a time, so the timeline fills in live,
  // until there's nothing left the system can do on its own.
  const stopRequested = useRef(false);
  const [autoRunning, setAutoRunning] = useState(false);

  async function runUntilDone() {
    if (working || !caseData) return;
    stopRequested.current = false;
    setAutoRunning(true);
    setActionError(null);
    let current: Case = caseData;
    try {
      for (let i = 0; i < 100 && current.tasks.length > 0 && !stopRequested.current; i++) {
        const next = [...current.tasks].sort((a, b) => Date.parse(a.due) - Date.parse(b.due))[0];
        setWorking(TASK_LABEL[next.kind] ?? next.kind);
        const r = await fetch(`/api/cases/${CASE_ID}/step`, { method: "POST" });
        if (!r.ok) throw new Error(`${r.status} ${r.statusText}`);
        current = await r.json();
        setCaseData(current);
      }
    } catch (e) {
      setActionError(`Run failed: ${e instanceof Error ? e.message : String(e)}`);
    } finally {
      setWorking(null);
      setAutoRunning(false);
    }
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
      .then((data: { current: string; models: ModelOption[] }) => {
        setModels(data.models);
        setModel(data.current);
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
      <Header health={health} models={models} model={model} onModelChange={chooseModel} />
      <main className="mx-auto grid max-w-6xl gap-6 px-4 py-8 sm:px-6 lg:grid-cols-[320px_1fr]">
        <aside className="space-y-6">
          <CaseCard caseData={caseData} error={caseError} onReset={resetCase} working={working} />
          <ClockCard
            caseData={caseData}
            onAdvance={advanceClock}
            working={working}
            autoRunning={autoRunning}
            onRunUntilDone={runUntilDone}
            onStop={() => (stopRequested.current = true)}
          />
          <SuppliersCard caseData={caseData} />
        </aside>
        <div className="min-w-0 space-y-6">
          <Progress caseData={caseData} />
          <WorkingBanner working={working} error={actionError} onDismiss={() => setActionError(null)} />
          <Inbox caseData={caseData} onResolve={resolveEscalation} working={working} />
          <Timeline caseData={caseData} onAddNote={addNote} />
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
  needs_correction: { label: "Wrong code, being fixed", style: "bg-rose-50 text-rose-700 ring-rose-200" },
  signed: { label: "Signed", style: "bg-emerald-50 text-emerald-700 ring-emerald-200" },
};

function CaseCard({
  caseData: c,
  error,
  onReset,
  working,
}: {
  caseData: Case | null;
  error: string | null;
  onReset: (scenario: Scenario) => void;
  working: string | null;
}) {
  const [scenario, setScenario] = useState<Scenario>(c?.scenario ?? "as_written");
  // Follow the case's scenario once it loads (and after each reset).
  useEffect(() => {
    if (c?.scenario) setScenario(c.scenario);
  }, [c?.scenario]);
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
        <Field label="Patient">
          <span className={`inline-flex rounded-full px-2 py-0.5 text-xs font-medium ring-1 ${PATIENT_STATUS[c.patient_status].style}`}>
            {PATIENT_STATUS[c.patient_status].label}
          </span>
          {c.delivery_preference && (
            <span className="mt-1 block text-xs text-slate-500">Delivery: {c.delivery_preference}</span>
          )}
        </Field>
        <Field label="Her cost (estimate)">
          {c.cost_estimate ? (
            <>
              <span className="font-semibold">${Number(c.cost_estimate.patient_share).toFixed(2)}</span>
              <span className="block text-xs text-slate-500">
                ${Number(c.cost_estimate.deductible_remaining).toFixed(2)} left on her deductible + 20% of the rest of $
                {Number(c.cost_estimate.approved_amount).toFixed(2)} (Medicare-approved)
              </span>
            </>
          ) : (
            <span className="text-xs text-slate-400">Worked out before we call her</span>
          )}
        </Field>
        <Field label="Written order">
          <span className={`inline-flex rounded-full px-2 py-0.5 text-xs font-medium ring-1 ${status.style}`}>
            {status.label}
          </span>
          {c.order_code && (
            <span className="mt-1 block text-xs text-slate-500">
              Code on order: <span className="font-mono">{c.order_code}</span>
              {c.order_code === c.equipment.hcpcs_code ? " ✓ matches" : ` ✗ needs ${c.equipment.hcpcs_code}`}
            </span>
          )}
        </Field>
        <Field label="Delivery">
          <span className={`inline-flex rounded-full px-2 py-0.5 text-xs font-medium ring-1 ${DELIVERY_STATUS[c.delivery_status].style}`}>
            {DELIVERY_STATUS[c.delivery_status].label}
          </span>
          {c.chosen_supplier && (
            <span className="mt-1 block text-xs text-slate-500">
              {c.suppliers.find((s) => s.id === c.chosen_supplier)?.name}
              {c.delivery_date ? ` · ${c.delivery_date}` : ""}
            </span>
          )}
        </Field>
        <Field label="Contact">
          {c.patient.phone ?? <span className="text-xs text-slate-400">No phone on file</span>}
          <span className="block text-xs text-slate-500">
            Medicare # <span className="font-mono">{c.patient.medicare_number ?? "—"}</span>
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

      <div className="mt-5 border-t border-slate-100 pt-4">
        <p className="text-[11px] font-medium uppercase tracking-wider text-slate-400">Demo scenario</p>
        <p className="mt-0.5 text-xs text-slate-600">
          Running: <span className="font-medium">{SCENARIOS[c.scenario ?? "as_written"].label}</span>
        </p>
      </div>
      <div className="mt-3 flex items-center gap-2">
        <select
          value={scenario}
          onChange={(e) => setScenario(e.target.value as Scenario)}
          title={SCENARIOS[scenario].hint}
          className="min-w-0 flex-1 rounded-md border border-slate-200 bg-white px-2 py-1 text-xs text-slate-700 outline-none focus:border-teal-500"
        >
          {(Object.keys(SCENARIOS) as Scenario[]).map((key) => (
            <option key={key} value={key}>
              {SCENARIOS[key].label}
            </option>
          ))}
        </select>
        <button
          onClick={() => onReset(scenario)}
          disabled={!!working}
          className="inline-flex items-center gap-1.5 rounded-md px-2.5 py-1 text-xs font-medium text-slate-500 ring-1 ring-slate-200 transition hover:bg-slate-50 hover:text-slate-800 disabled:cursor-wait disabled:opacity-60"
        >
          {working === "Resetting the case" && <Spinner />}
          {working === "Resetting the case" ? "Resetting…" : "Reset case"}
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

  const [filter, setFilter] = useState<Actor | "all">("all");
  const [newestFirst, setNewestFirst] = useState(false);

  const allEvents = caseData?.timeline ?? [];
  const start = allEvents[0]?.at ?? "";
  const filtered = allEvents.filter((ev) => filter === "all" || ev.actor === filter);
  const events = newestFirst ? [...filtered].reverse() : filtered;
  const counts = { system: 0, ai: 0, advocate: 0 } as Record<Actor, number>;
  allEvents.forEach((ev) => (counts[ev.actor] += 1));

  return (
    <Card title={`Timeline${allEvents.length ? ` · ${allEvents.length}` : ""}`}>
      {allEvents.length > 0 && (
        <div className="-mt-1 mb-5 flex flex-wrap items-center gap-2">
          {(["all", "system", "ai", "advocate"] as const).map((f) => {
            const active = filter === f;
            const label = f === "all" ? `All · ${allEvents.length}` : `${ACTOR[f].label} · ${counts[f]}`;
            return (
              <button
                key={f}
                onClick={() => setFilter(f)}
                className={`rounded-full px-2.5 py-1 text-xs font-medium ring-1 transition ${
                  active ? "bg-slate-900 text-white ring-slate-900" : "bg-white text-slate-600 ring-slate-200 hover:bg-slate-50"
                }`}
              >
                {label}
              </button>
            );
          })}
          <span className="flex-1" />
          <button
            onClick={() => setNewestFirst((v) => !v)}
            className="rounded-full px-2.5 py-1 text-xs font-medium text-slate-500 ring-1 ring-slate-200 transition hover:bg-slate-50"
          >
            {newestFirst ? "↑ Newest first" : "↓ Oldest first"}
          </button>
        </div>
      )}
      {filter === "system" && (
        <p className="-mt-2 mb-4 text-xs text-slate-500">
          Every decision the system made: plain code, no AI. Claude only makes the calls and reads them.
        </p>
      )}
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
        <p className="py-6 text-center text-sm text-slate-400">
          {allEvents.length === 0 ? "Nothing has happened on this case yet." : "Nothing from this actor yet."}
        </p>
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
                      Day {dayNumber(ev.at, start)} · {formatSimTime(ev.at)}
                    </time>
                  </div>
                  <p className="mt-1 text-sm leading-relaxed text-slate-800">{ev.text}</p>
                  {ev.call !== null && caseData.calls[ev.call]?.transcript.length > 0 && (
                    <CallTranscript call={caseData.calls[ev.call]} />
                  )}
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

function ClockCard({
  caseData,
  onAdvance,
  working,
  autoRunning,
  onRunUntilDone,
  onStop,
}: {
  caseData: Case | null;
  onAdvance: (hours: number) => Promise<void>;
  working: string | null;
  autoRunning: boolean;
  onRunUntilDone: () => void;
  onStop: () => void;
}) {
  const [clicked, setClicked] = useState<number | null>(null);

  async function step(hours: number) {
    setClicked(hours);
    await onAdvance(hours);
    setClicked(null);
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
          {autoRunning ? (
            <button
              onClick={onStop}
              className="mt-4 inline-flex w-full items-center justify-center gap-2 rounded-lg bg-slate-900 px-3 py-2.5 text-sm font-semibold text-white shadow-sm transition hover:bg-slate-700"
            >
              <Spinner /> Running… click to stop after this step
            </button>
          ) : (
            <button
              onClick={onRunUntilDone}
              disabled={!!working || caseData.tasks.length === 0}
              className="mt-4 inline-flex w-full items-center justify-center gap-2 rounded-lg bg-teal-600 px-3 py-2.5 text-sm font-semibold text-white shadow-sm transition hover:bg-teal-700 disabled:cursor-not-allowed disabled:opacity-50"
            >
              <svg viewBox="0 0 24 24" className="h-4 w-4" fill="currentColor">
                <path d="M8 5.1v13.8a1 1 0 0 0 1.5.9l11-6.9a1 1 0 0 0 0-1.7l-11-6.9A1 1 0 0 0 8 5.1Z" />
              </svg>
              {caseData.tasks.length === 0 ? "Nothing left to run" : "Run until done"}
            </button>
          )}
          <div className="mt-2 grid grid-cols-3 gap-2">
            {[
              { label: "+1 hour", hours: 1 },
              { label: "+1 day", hours: 24 },
              { label: "+1 week", hours: 168 },
            ].map((b) => (
              <button
                key={b.hours}
                onClick={() => step(b.hours)}
                disabled={!!working}
                className="inline-flex items-center justify-center gap-1.5 rounded-lg border border-slate-200 bg-white px-3 py-2 text-sm font-medium text-slate-700 shadow-sm transition hover:border-teal-300 hover:bg-teal-50 hover:text-teal-800 disabled:cursor-wait disabled:opacity-60"
              >
                {working && clicked === b.hours && <Spinner />}
                {b.label}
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

function Spinner() {
  return <span className="h-3 w-3 animate-spin rounded-full border-2 border-current border-t-transparent opacity-70" />;
}

function WorkingBanner({ working, error, onDismiss }: { working: string | null; error: string | null; onDismiss: () => void }) {
  if (error) {
    return (
      <div className="flex items-start justify-between gap-3 rounded-xl border border-rose-200 bg-rose-50 px-4 py-3 text-sm text-rose-700">
        <span>{error}</span>
        <button onClick={onDismiss} className="text-xs font-medium text-rose-500 hover:text-rose-700">
          Dismiss
        </button>
      </div>
    );
  }
  if (!working) return null;
  return (
    <div className="flex items-center gap-3 rounded-xl border border-violet-200 bg-violet-50 px-4 py-3 text-sm text-violet-800">
      <span className="h-4 w-4 shrink-0 animate-spin rounded-full border-2 border-violet-300 border-t-violet-600" />
      <div>
        <p className="font-medium">{working}…</p>
        <p className="text-xs text-violet-600">Phone calls are simulated with Claude in real time, so this can take a little while.</p>
      </div>
    </div>
  );
}

const SUPPLIER_STATUS: Record<SupplierStatus, { label: string; dot: string; chip: string }> = {
  not_called: { label: "Not called", dot: "bg-slate-300", chip: "text-slate-400" },
  no_answer: { label: "No answer", dot: "bg-amber-400", chip: "bg-amber-50 text-amber-700" },
  cannot_serve: { label: "Can't serve", dot: "bg-rose-400", chip: "bg-rose-50 text-rose-700" },
  can_serve: { label: "Can serve", dot: "bg-emerald-500", chip: "bg-emerald-50 text-emerald-700" },
  unclear: { label: "Unclear", dot: "bg-violet-400", chip: "bg-violet-50 text-violet-700" },
  call_back: { label: "Calling back", dot: "bg-amber-400", chip: "bg-amber-50 text-amber-700" },
  dropped: { label: "Dropped", dot: "bg-rose-400", chip: "bg-rose-50 text-rose-700" },
  cancelled: { label: "Cancelled", dot: "bg-slate-400", chip: "bg-slate-100 text-slate-600" },
};

// "1820 N Clark St, Chicago, IL 60614" -> "Chicago 60614"
function shortArea(address: string): string {
  const parts = address.split(",").map((p) => p.trim());
  const city = parts[1] ?? "";
  const zip = (parts[2] ?? "").split(" ")[1] ?? "";
  return `${city} ${zip}`.trim();
}

function SuppliersCard({ caseData }: { caseData: Case | null }) {
  const suppliers = caseData?.suppliers ?? [];
  const called = suppliers.filter((s) => s.status !== "not_called").length;
  const canServe = suppliers.filter((s) => s.status === "can_serve").length;

  return (
    <Card title={suppliers.length ? `Suppliers · ${called}/${suppliers.length} called` : "Suppliers"}>
      {!caseData ? (
        <div className="space-y-2">
          {[0, 1, 2, 3].map((i) => (
            <div key={i} className="h-8 animate-pulse rounded bg-slate-100" />
          ))}
        </div>
      ) : (
        <>
          {canServe > 0 && (
            <p className="mb-3 rounded-lg bg-emerald-50 px-3 py-2 text-xs font-medium text-emerald-700 ring-1 ring-emerald-100">
              {canServe} supplier{canServe === 1 ? "" : "s"} can serve Eleanor
            </p>
          )}
          <ul className="-mx-2 max-h-[420px] space-y-0.5 overflow-y-auto">
            {suppliers.map((sup) => {
              const st = SUPPLIER_STATUS[sup.status];
              return (
                <li
                  key={sup.id}
                  className={`rounded-lg px-2 py-1.5 ${sup.id === caseData.chosen_supplier ? "bg-teal-50 ring-1 ring-teal-200" : "hover:bg-slate-50"}`}
                  title={`${sup.phone} · ${sup.address}`}
                >
                  <div className="flex items-center gap-2.5">
                    <span className={`h-2 w-2 shrink-0 rounded-full ${st.dot}`} />
                    <div className="min-w-0 flex-1">
                      <p className={`truncate text-sm ${sup.status === "not_called" ? "text-slate-500" : "font-medium text-slate-800"}`}>
                        {sup.name}
                      </p>
                      <p className="truncate text-[11px] text-slate-400">{sup.note ?? shortArea(sup.address)}</p>
                    </div>
                    {sup.id === caseData.chosen_supplier ? (
                      <span className="shrink-0 rounded bg-teal-600 px-1.5 py-0.5 text-[10px] font-semibold text-white">Chosen</span>
                    ) : (
                      sup.status !== "not_called" && (
                        <span className={`shrink-0 rounded px-1.5 py-0.5 text-[10px] font-semibold ${st.chip}`}>{st.label}</span>
                      )
                    )}
                  </div>
                </li>
              );
            })}
          </ul>
        </>
      )}
    </Card>
  );
}

function Inbox({
  caseData,
  onResolve,
  working,
}: {
  caseData: Case | null;
  onResolve: (index: number, note: string) => Promise<void>;
  working: string | null;
}) {
  if (!caseData) return null;
  const items = caseData.escalations.map((e, index) => ({ ...e, index }));
  const open = items.filter((e) => !e.resolved_at);
  const resolved = items.filter((e) => e.resolved_at);
  const start = caseData.timeline[0]?.at ?? caseData.now;

  if (caseData.delivery_status === "delivered" && open.length === 0) {
    const supplier = caseData.suppliers.find((s) => s.id === caseData.chosen_supplier);
    return (
      <div className="flex items-center gap-3 rounded-xl border border-emerald-300 bg-emerald-600 px-4 py-3 text-sm text-white shadow-sm">
        <svg viewBox="0 0 24 24" className="h-5 w-5 shrink-0" fill="none" stroke="currentColor" strokeWidth={2.4} strokeLinecap="round" strokeLinejoin="round">
          <path d="M20 6 9 17l-5-5" />
        </svg>
        <span>
          <span className="font-semibold">Case complete.</span> Eleanor has her wheelchair
          {supplier ? ` from ${supplier.name}` : ""}.{" "}
          {items.length === 0 ? "No care advocate was needed." : `A care advocate stepped in ${items.length} time${items.length === 1 ? "" : "s"}.`}
        </span>
      </div>
    );
  }

  if (items.length === 0) {
    return (
      <div className="flex items-center gap-3 rounded-xl border border-emerald-200 bg-emerald-50/60 px-4 py-3 text-sm text-emerald-800">
        <svg viewBox="0 0 24 24" className="h-4 w-4 shrink-0" fill="none" stroke="currentColor" strokeWidth={2.2} strokeLinecap="round" strokeLinejoin="round">
          <path d="M20 6 9 17l-5-5" />
        </svg>
        <span>
          <span className="font-medium">Nothing needs a human.</span> The system is handling this case on its own.
        </span>
      </div>
    );
  }

  return (
    <section className={`rounded-xl border shadow-sm ${open.length ? "border-amber-300 bg-amber-50/40" : "border-slate-200 bg-white"}`}>
      <h2 className="flex items-center gap-2 border-b border-amber-200/60 px-5 py-3 text-xs font-semibold uppercase tracking-wider text-amber-800">
        <svg viewBox="0 0 24 24" className="h-4 w-4" fill="none" stroke="currentColor" strokeWidth={2.2} strokeLinecap="round" strokeLinejoin="round">
          <path d="M12 9v4m0 4h.01M10.3 3.9 1.8 18a2 2 0 0 0 1.7 3h17a2 2 0 0 0 1.7-3L13.7 3.9a2 2 0 0 0-3.4 0Z" />
        </svg>
        Needs a care advocate · {open.length} open
      </h2>
      <div className="space-y-3 p-4">
        {open.length === 0 && <p className="px-1 text-sm text-slate-500">All escalations are resolved.</p>}
        {open.map((e) => (
          <OpenEscalation key={e.index} e={e} start={start} onResolve={onResolve} working={working} />
        ))}
        {resolved.length > 0 && (
          <details className="group rounded-lg px-1">
            <summary className="cursor-pointer list-none text-xs font-medium text-slate-500 hover:text-slate-700">
              <span className="group-open:hidden">▸</span>
              <span className="hidden group-open:inline">▾</span> {resolved.length} resolved
            </summary>
            <ul className="mt-2 space-y-2">
              {resolved.map((e) => (
                <li key={e.index} className="rounded-lg border border-slate-200 bg-white px-3 py-2 text-sm">
                  <p className="text-slate-500 line-through decoration-slate-300">{e.reason}</p>
                  <p className="mt-1 text-slate-700">
                    <span className="font-medium text-teal-700">Advocate:</span> {e.resolution}
                  </p>
                </li>
              ))}
            </ul>
          </details>
        )}
      </div>
    </section>
  );
}

const RESUME_LABEL: Partial<Record<TaskKind, string>> = {
  request_order: "the system will call the PCP's office again",
  book_delivery: "the system will call the supplier again to book",
  send_order: "the system will ask the PCP's office to fax the order again",
  confirm_with_supplier: "the system will check with the supplier again",
  update_patient: "the system will call Eleanor again about the delivery",
  reschedule_delivery: "the system will ask the supplier again to move the date",
  check_delivered: "the system will call Eleanor again to check it arrived",
  call_patient: "the system will call Eleanor again",
};

function OpenEscalation({
  e,
  start,
  onResolve,
  working,
}: {
  e: Escalation & { index: number };
  start: string;
  onResolve: (index: number, note: string) => Promise<void>;
  working: string | null;
}) {
  const [note, setNote] = useState("");
  return (
    <div className="rounded-lg border border-amber-200 bg-white p-4 shadow-sm">
      <p className="text-xs text-amber-700">
        Day {dayNumber(e.at, start)} · {formatSimTime(e.at)}
      </p>
      <p className="mt-1 text-sm font-medium leading-relaxed text-slate-900">{e.reason}</p>
      <form
        className="mt-3 flex flex-col gap-2 sm:flex-row"
        onSubmit={(ev) => {
          ev.preventDefault();
          if (note.trim()) onResolve(e.index, note.trim()).then(() => setNote(""));
        }}
      >
        <input
          value={note}
          onChange={(ev) => setNote(ev.target.value)}
          placeholder="What did you do? e.g. Called her, she's on board"
          className="min-w-0 flex-1 rounded-lg border border-slate-300 px-3 py-2 text-sm outline-none transition placeholder:text-slate-400 focus:border-amber-500 focus:ring-4 focus:ring-amber-500/15"
        />
        <button
          type="submit"
          disabled={!note.trim() || !!working}
          className="rounded-lg bg-amber-600 px-4 py-2 text-sm font-medium text-white shadow-sm transition hover:bg-amber-700 disabled:cursor-not-allowed disabled:opacity-40"
        >
          Resolve
        </button>
      </form>
      <p className="mt-2 text-xs text-slate-400">
        {e.resume ? `Once resolved, ${RESUME_LABEL[e.resume] ?? `the system will retry: ${e.resume}`}.` : "Nothing is retried automatically after this one."}
      </p>
    </div>
  );
}

type StepState = "done" | "active" | "blocked" | "waiting";

function Progress({ caseData: c }: { caseData: Case | null }) {
  if (!c) return null;
  const open = c.escalations.filter((e) => !e.resolved_at).length > 0;
  const chosen = c.suppliers.find((s) => s.id === c.chosen_supplier);
  const able = c.suppliers.filter((s) => s.status === "can_serve");
  const called = c.suppliers.filter((s) => s.status !== "not_called").length;

  const steps: { title: string; detail: string; state: StepState }[] = [
    {
      title: "Signed order",
      detail:
        c.order_status === "signed"
          ? `Signed · ${c.order_code} ✓`
          : c.order_status === "needs_correction"
            ? `Wrong code (${c.order_code}), fixing`
            : c.order_status === "requested"
              ? "With Dr. Chen to sign"
              : "Verbal only",
      state: c.order_status === "signed" ? "done" : c.order_status === "needs_correction" ? "blocked" : "active",
    },
    {
      title: "Supplier",
      detail: chosen ? chosen.name : able.length ? `${able.length} can serve` : `${called}/${c.suppliers.length} called`,
      state: chosen && ["confirmed", "delivered"].includes(c.delivery_status) ? "done" : able.length || chosen ? "active" : "active",
    },
    {
      title: "Eleanor on board",
      detail:
        c.patient_status === "agreed"
          ? "Agreed · knows her cost"
          : c.patient_status === "not_contacted"
            ? "Not contacted yet"
            : PATIENT_STATUS[c.patient_status].label,
      state:
        c.patient_status === "agreed"
          ? "done"
          : ["declined", "unclear"].includes(c.patient_status)
            ? "blocked"
            : c.patient_status === "not_contacted"
              ? "waiting"
              : "active",
    },
    {
      title: "Delivered",
      detail:
        c.delivery_status === "delivered"
          ? "Case complete"
          : c.delivery_date && c.delivery_status !== "not_started"
            ? c.delivery_date
            : DELIVERY_STATUS[c.delivery_status].label,
      state: c.delivery_status === "delivered" ? "done" : c.delivery_status === "not_started" ? "waiting" : "active",
    },
  ];

  const dot: Record<StepState, string> = {
    done: "bg-emerald-500 text-white ring-emerald-500",
    active: "bg-white text-teal-600 ring-teal-400",
    blocked: "bg-white text-rose-600 ring-rose-400",
    waiting: "bg-white text-slate-300 ring-slate-200",
  };

  return (
    <section className="rounded-xl border border-slate-200 bg-white p-4 shadow-sm">
      <div className="mb-3 flex items-center justify-between">
        <h2 className="text-xs font-semibold uppercase tracking-wider text-slate-500">Progress</h2>
        {open && <span className="rounded-full bg-amber-100 px-2 py-0.5 text-[11px] font-medium text-amber-800">Waiting on an advocate</span>}
      </div>
      <ol className="grid grid-cols-2 gap-3 sm:grid-cols-4">
        {steps.map((st, i) => (
          <li key={st.title} className="flex min-w-0 items-start gap-2.5">
            <span className={`grid h-6 w-6 shrink-0 place-items-center rounded-full text-[11px] font-bold ring-2 ${dot[st.state]}`}>
              {st.state === "done" ? "✓" : i + 1}
            </span>
            <div className="min-w-0">
              <p className={`text-sm font-medium ${st.state === "waiting" ? "text-slate-400" : "text-slate-800"}`}>{st.title}</p>
              <p className={`truncate text-xs ${st.state === "blocked" ? "text-rose-600" : "text-slate-500"}`} title={st.detail}>
                {st.detail}
              </p>
            </div>
          </li>
        ))}
      </ol>
    </section>
  );
}
