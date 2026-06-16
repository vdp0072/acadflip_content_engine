# Context Seed 1

## Session Summary

- Project: `acadflip_content_API`, an AI educational content generation service.
- Source requirements: `prd.md` describes a pipeline that generates:
  - learning objectives and lesson plan
  - slides
  - MCQs
  - quiz questions
  - packaged `Interactive Deck JSON`
- The repo started as a near-empty workspace with only `prd.md`.
- Implemented so far:
  - FastAPI app entrypoint in `acadflip_content_api/server.py`
  - Pydantic request/response schemas in `acadflip_content_api/schemas.py`
  - Staged generation pipeline in `acadflip_content_api/pipeline.py`
  - Rule-based validation and repair in `acadflip_content_api/validation.py`
  - File-based checkpointing and resume support in `acadflip_content_api/checkpoints.py`
  - Token/cost observability helpers in `acadflip_content_api/observability.py`
  - Deterministic structured provider in `acadflip_content_api/llm.py`
  - CLI runner in `acadflip_content_api/main.py`
  - Tests for pipeline behavior and in-process API wiring
- Verification completed:
  - `venv/bin/python -m unittest discover -s tests -v` passes
  - `venv/bin/python -m compileall acadflip_content_api tests` passes
- The venv exists at `venv/` and includes `fastapi`, `pydantic`, `uvicorn`, and `httpx`.

## Current Implementation State

- The codebase is now a working scaffold, not just a PRD.
- The pipeline is deterministic and testable, but it does not yet call real OpenAI models.
- The API job execution is currently in-memory/thread-based.
- The current tests validate behavior in-process and via the app object, not a full deployment stack.

## Pending Tasks

1. Replace the deterministic LLM stub with real OpenAI structured-output calls.
2. Enforce schema-constrained generation at the model boundary, not only through post-validation.
3. Add the LLM validator stage and GPT-5.3 escalation path from the PRD.
4. Wire token usage and cost tracking to actual model response metadata.
5. Implement durable async job execution and persistence beyond in-memory registry state.
6. Add ingestion for optional lecture notes, PDF/text reference material, and difficulty overrides.
7. Tighten packaging and metadata derivation to match the final PRD output contract exactly.
8. Expand tests for failure paths, validator escalation, and downstream invalidation behavior with real model-like responses.

## Useful Files

- [prd.md](/home/viren_ubuntu/projects/acadflip_content_API/prd.md)
- [acadflip_content_api/pipeline.py](/home/viren_ubuntu/projects/acadflip_content_API/acadflip_content_api/pipeline.py)
- [acadflip_content_api/server.py](/home/viren_ubuntu/projects/acadflip_content_API/acadflip_content_api/server.py)
- [tests/test_pipeline.py](/home/viren_ubuntu/projects/acadflip_content_API/tests/test_pipeline.py)
- [tests/test_api.py](/home/viren_ubuntu/projects/acadflip_content_API/tests/test_api.py)
