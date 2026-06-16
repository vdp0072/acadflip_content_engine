# Context Seed 4

## Session Summary

- Project: `acadflip_content_API`, now split conceptually into:
  - `BE/` for the backend service
  - `FE/` for the React/Vite/TypeScript frontend
- The backend remains file-backed for v1:
  - job records and checkpoints stay on disk
  - generated artifacts stay under `output/`
  - no database has been introduced
- The FE is an API client/dashboard that submits generation jobs, polls job status, and renders the saved deck/artifact/cost payloads returned by the backend.
- The current pipeline is still the same staged educational content flow:
  - learning plan
  - slides
  - MCQs
  - quiz
  - packaged interactive deck

## What Changed This Session

- Added explicit root-level backend wrappers:
  - `BE/app.py`
  - `BE/main.py`
  - `BE/README.md`
- Added frontend scaffold under `FE/`:
  - Vite + React + TypeScript app
  - request form for topic, subtopics, audience, and optional source material
  - job polling
  - deck rendering
  - artifact manifest rendering
  - detailed cost breakdown rendering
- Added backend artifact APIs in `acadflip_content_api/server.py`:
  - `GET /jobs/{job_id}/artifacts`
  - `GET /jobs/{job_id}/artifacts/{artifact_name}`
  - CORS support via `ACADFLIP_CORS_ORIGINS`
- Added a detailed cost breakdown shape:
  - per-model line items with `model`, `input_tokens`, `output_tokens`, `input_cost_usd`, `output_cost_usd`, `total_cost_usd`
  - persisted per-run and global CSV artifacts
- Updated the learning-plan output budget to `1500` tokens.
- Added parse-failure handling in the OpenAI client and pipeline:
  - malformed JSON now raises a typed parse error
  - generation and validation parse failures are retried through the pipeline retry loop
  - logging now includes raw text length and finish reason when parse failures happen

## Verified

- Backend tests currently pass:
  - `venv/bin/python -m unittest tests.test_llm tests.test_pipeline tests.test_api`
  - `21 tests OK`
- Python compile check passed for backend packages:
  - `venv/bin/python -m compileall acadflip_content_api BE`
- The backend parse-retry regression test is in place and passes.
- The live failure seen most recently was:
  - parse failure in `learning_plan`
  - `Unterminated string starting at: line 1 column 32832`
  - fixed by the new parse retry path
- The other live failure observed earlier was a backend request timeout, which was traced to the OpenAI call path rather than FE rendering.

## Important Decisions

- Keep backend v1 file-backed; defer a database until there is a concrete need.
- Keep FE and BE as separate root-level folders.
- Treat the backend output directory as the artifact source of truth.
- Prefer explicit artifact endpoints over FE-side filesystem access.
- Retry malformed JSON responses instead of failing immediately on parse errors.

## Pending Tasks

1. Re-run a live E2E generation now that parse retries and the `learning_plan` budget update are in place.
2. If live truncation persists, tune the prompt/schema further or add a second-stage repair prompt for malformed JSON.
3. Clean up FE install state if needed:
   - `npm install` hit registry/network issues in this environment
   - the FE `vite` version was bumped to `^6.4.2`, but the lockfile still needs regeneration on a machine with registry access
4. Consider adding a simple backend health/status banner in the FE so API-offline cases are clearer.

## Useful Files

- [BE/app.py](/home/viren_ubuntu/projects/acadflip_content_API/BE/app.py)
- [BE/main.py](/home/viren_ubuntu/projects/acadflip_content_API/BE/main.py)
- [FE/src/App.tsx](/home/viren_ubuntu/projects/acadflip_content_API/FE/src/App.tsx)
- [acadflip_content_api/server.py](/home/viren_ubuntu/projects/acadflip_content_API/acadflip_content_api/server.py)
- [acadflip_content_api/llm.py](/home/viren_ubuntu/projects/acadflip_content_API/acadflip_content_api/llm.py)
- [acadflip_content_api/pipeline.py](/home/viren_ubuntu/projects/acadflip_content_API/acadflip_content_api/pipeline.py)
- [acadflip_content_api/prompts.py](/home/viren_ubuntu/projects/acadflip_content_API/acadflip_content_api/prompts.py)
- [tests/test_pipeline.py](/home/viren_ubuntu/projects/acadflip_content_API/tests/test_pipeline.py)
- [tests/test_api.py](/home/viren_ubuntu/projects/acadflip_content_API/tests/test_api.py)
