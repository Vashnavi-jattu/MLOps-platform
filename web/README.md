# MLOPs dashboard

A Next.js (App Router, TypeScript) dashboard for the MLOPs control API. It
reads and changes data only through the REST API at `/api/v1`; it never
connects to MLflow, the platform database, or Docker directly.

## Run locally

```bash
# In the repository root: tracking stack and control API
make services-up
mlops api                      # http://127.0.0.1:8000, docs at /docs

# In this folder
npm install
npm run dev                    # http://localhost:3000
```

Set `NEXT_PUBLIC_API_URL` if the API is not at
`http://localhost:8000/api/v1`. The API allows requests from
`http://localhost:3000` by default; set `MLOPS_CORS_ORIGINS` when serving
the dashboard from another origin.

## Checks

```bash
npm run lint
npm run typecheck
npm test
npm run build
```

## Pages

| Route | Purpose |
| --- | --- |
| `/` | Overview: project and model counts, tracking server status |
| `/projects` | List projects and create one from a form |
| `/projects/[id]` | Project configuration, start training, operations |
| `/projects/[id]/experiments` | Runs with metrics, parameters, and comparison charts |
| `/projects/[id]/experiments/[runId]` | Run details, lineage, and artifacts |
| `/models` | Registered models with latest version and aliases |
| `/models/[name]` | Version history, lineage, metrics, register and promote |
