# Frontend

React + Vite + TypeScript UI for the content generation service.

Set `VITE_API_BASE_URL` if the backend is not running on `http://127.0.0.1:8000`.

```bash
npm install
npm run dev
```

The main screen submits generation jobs and shows job progress. Completed jobs expose artifact links that open frontend-rendered review pages at `/jobs/:jobId/artifacts/:artifactName`.
