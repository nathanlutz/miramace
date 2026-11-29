# DME Coordinator

Prototype for automating Medicare DME case coordination (supplier, PCP, patient).

```
backend/    Python + FastAPI + Anthropic SDK  (main.py is the whole backend)
frontend/   React + TypeScript + Vite + Tailwind
```

## Prerequisites

- [uv](https://docs.astral.sh/uv/) (manages Python and dependencies)
- Node.js 20+
- Anthropic credentials: `ANTHROPIC_API_KEY`, or `ant auth login`

## Run

In two terminals:

```bash
cd backend && uv run fastapi dev main.py     # http://localhost:8000
cd frontend && npm install && npm run dev    # http://localhost:5173
```

Open http://localhost:5173. The frontend sends `/api/*` requests to the backend.
