# SettleSense analyst interface

React, TypeScript, Vite, Tailwind CSS, Recharts, and Lucide power the local analyst workspace. It provides an overview, full-dataset trade search and paging, exception investigation, simulation controls, counterparty profiles, system monitoring, audit history, and persisted risk assessment details.

## Start it locally

Run the API, PostgreSQL, Redpanda, and worker as described in the [development guide](../DEVELOPMENT.md). Then open another PowerShell terminal in `frontend/`:

```powershell
npm install
npm run dev
```

Open `http://127.0.0.1:5173`. Vite proxies `/api` requests to `http://127.0.0.1:8000`, so browser requests use the same origin during local development.

If `APP_ACCESS_TOKEN` is configured in the backend `.env`, enter the same value at the sign-in screen. The token stays in the current browser session and is sent as a bearer token. Leave it unset only for a local-only development setup; set a long random value before sharing or hosting the backend.

The dashboard refreshes trade and exception lists every 10 seconds. A simulation run polls its event progress for up to 36 seconds; the worker continues independently if it needs more time. The trade detail drawer can request a saved risk score when local ML artifacts are installed. Risk output is always labeled synthetic.

## Check the frontend

```powershell
npm run build
```

The build runs TypeScript checks and creates static assets in `dist/`.
