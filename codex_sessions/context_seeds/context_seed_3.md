# Context Seed 3

## Session Summary

- Project: `acadflip_content_API`, an AI educational content generation service for structured teaching modules.
- This session focused on hardening the pipeline and making the service easier to operate.
- The current implementation now includes:
  - FastAPI app entrypoint and async job API in `acadflip_content_api/server.py`
  - Pydantic request/response schemas in `acadflip_content_api/schemas.py`
  - Staged generation pipeline in `acadflip_content_api/pipeline.py`
  - Rule-based validation and repair in `acadflip_content_api/validation.py`
  - File-based checkpointing and resume support in `acadflip_content_api/checkpoints.py`
  - Token/cost observability helpers in `acadflip_content_api/observability.py`
  - OpenAI-backed structured output provider and validator in `acadflip_content_api/llm.py`
  - `.env` loader in `acadflip_content_api/env.py`
  - CLI runner in `acadflip_content_api/main.py`
  - Tests covering pipeline behavior, API wiring, live OpenAI integration, escalation, durability, failure paths, and job listing/status responses

## What Changed This Session

- Added source-material prompting support:
  - `lecture_notes` and `reference_material` are now carried into pipeline context
  - learning-plan and slides prompts explicitly reference supplied source material
  - large source text is truncated before being injected into prompts
- Added job-level cost/latency instrumentation:
  - `PipelineResult.to_dict()` now includes a `metrics_summary`
  - the summary contains per-stage token, cost, latency, repair, and escalation data
  - completed API job results now surface that summary as well
- Improved operational API visibility:
  - added `GET /jobs`
  - enriched `GET /jobs/{job_id}` with `current_stage`, `completed_stages`, `updated_at`, and `metrics_summary`
  - job list responses now provide a concise operational view instead of the full deck payload
- Added broader failure-path coverage:
  - malformed slides payload repair
  - retry exhaustion on unrecoverable validation failure
  - partial-failure resume after a quiz-stage crash
  - failed-job persistence across restart
- Hardened async durability:
  - job envelopes are persisted to disk under `checkpoint_root/jobs/<job_id>.json`
  - queued/running jobs are automatically resumed on app startup

## Verified

- Full test suite passed after the latest changes.
- Live OpenAI path was previously verified end to end.
- Live validator escalation now works with `gpt-5.4`, not `gpt-5.3`.
- The pipeline still uses code-based packaging.
- Checkpoint reuse and dependency invalidation remain covered and working.

## Important Design Decisions

- Keep source notes/reference material as prompt guidance for now, not a hard validator rule.
- Keep job persistence file-based and simple; use checkpoints for content durability and a separate job envelope for API durability.
- Keep in-process threads for now; the new durability layer is an intermediate step, not a full worker queue.
- Use `gpt-5.4-mini` for validator review and `gpt-5.4` for escalation.

## Pending Tasks

1. Replace in-process thread execution with a real worker/queue model for production-grade async processing.
2. Consider explicit source-grounding validation later if you want the system to enforce use of lecture notes/reference material, not just prompt it.
3. Optional operational follow-ups:
   - add a job metrics export or dashboard-friendly shape if needed
   - add more live smoke tests only if desired

## Useful Files

- [acadflip_content_api/server.py](/home/viren_ubuntu/projects/acadflip_content_API/acadflip_content_api/server.py)
- [acadflip_content_api/pipeline.py](/home/viren_ubuntu/projects/acadflip_content_API/acadflip_content_api/pipeline.py)
- [acadflip_content_api/llm.py](/home/viren_ubuntu/projects/acadflip_content_API/acadflip_content_api/llm.py)
- [tests/test_api.py](/home/viren_ubuntu/projects/acadflip_content_API/tests/test_api.py)
- [tests/test_pipeline.py](/home/viren_ubuntu/projects/acadflip_content_API/tests/test_pipeline.py)
- [tests/test_live_pipeline.py](/home/viren_ubuntu/projects/acadflip_content_API/tests/test_live_pipeline.py)

