from __future__ import annotations

import json
import logging
import os
import socket
import time
from dataclasses import dataclass
from typing import Any, Protocol
from urllib import error, request

from .env import load_env_file
from .models import TopicRequest
from .observability import estimate_usage
from .prompts import build_review_prompt_request, build_stage_prompt_request, json_safe_context


logger = logging.getLogger(__name__)


class LLMResponseParseError(RuntimeError):
    def __init__(
        self,
        stage_name: str,
        model_name: str,
        response_kind: str,
        raw_text_length: int,
        finish_reason: str | None,
    ) -> None:
        self.stage_name = stage_name
        self.model_name = model_name
        self.response_kind = response_kind
        self.raw_text_length = raw_text_length
        self.finish_reason = finish_reason
        reason = finish_reason or "unknown"
        super().__init__(
            f"{stage_name} {response_kind} JSON parse failed "
            f"(model={model_name}, raw_text_length={raw_text_length}, finish_reason={reason})"
        )


@dataclass(slots=True)
class StageGeneration:
    payload: dict[str, Any]
    raw_text: str
    model_name: str
    prompt: str
    prompt_tokens: int
    completion_tokens: int
    estimated_cost_usd: float


@dataclass(slots=True)
class LLMValidationResult:
    needs_revision: bool
    severity: str
    issues: list[str]
    summary: str
    model_name: str
    prompt: str
    raw_text: str
    prompt_tokens: int
    completion_tokens: int
    estimated_cost_usd: float
    escalated: bool = False


def _extract_finish_reason(response: dict[str, Any]) -> str | None:
    finish_reason = response.get("finish_reason")
    if isinstance(finish_reason, str) and finish_reason.strip():
        return finish_reason.strip()

    output = response.get("output", [])
    if isinstance(output, list):
        for item in output:
            if not isinstance(item, dict):
                continue
            candidate = item.get("finish_reason") or item.get("status")
            if isinstance(candidate, str) and candidate.strip():
                return candidate.strip()
            content = item.get("content", [])
            if not isinstance(content, list):
                continue
            for part in content:
                if not isinstance(part, dict):
                    continue
                candidate = part.get("finish_reason") or part.get("status")
                if isinstance(candidate, str) and candidate.strip():
                    return candidate.strip()
    return None


def _parse_json_payload(
    stage_name: str,
    model_name: str,
    response_kind: str,
    raw_text: str,
    response: dict[str, Any],
) -> dict[str, Any]:
    try:
        return json.loads(raw_text)
    except json.JSONDecodeError as exc:
        finish_reason = _extract_finish_reason(response)
        logger.warning(
            "%s %s JSON parse failed (model=%s, raw_text_length=%s, finish_reason=%s)",
            stage_name,
            response_kind,
            model_name,
            len(raw_text),
            finish_reason or "unknown",
        )
        raise LLMResponseParseError(
            stage_name=stage_name,
            model_name=model_name,
            response_kind=response_kind,
            raw_text_length=len(raw_text),
            finish_reason=finish_reason,
        ) from exc


class StructuredProvider(Protocol):
    def generate(
        self,
        stage_name: str,
        request: TopicRequest,
        context: dict[str, Any],
        model_name: str,
        validator_feedback: list[str] | None = None,
    ) -> StageGeneration:
        raise NotImplementedError


class LLMStageValidator(Protocol):
    def review(
        self,
        stage_name: str,
        request: TopicRequest,
        payload: dict[str, Any],
        context: dict[str, Any],
        model_name: str,
        issues: list[str] | None = None,
        escalated: bool = False,
    ) -> LLMValidationResult:
        raise NotImplementedError


@dataclass(slots=True)
class OpenAIProviderConfig:
    api_key: str
    base_url: str = "https://api.openai.com"
    organization: str | None = None
    project: str | None = None
    timeout_seconds: float = 180.0
    request_retries: int = 2
    cost_per_1k_tokens: float = 0.0


class OpenAIResponsesStructuredProvider:
    def __init__(self, config: OpenAIProviderConfig) -> None:
        self.config = config

    @classmethod
    def from_env(cls, cost_per_1k_tokens: float = 0.0) -> "OpenAIResponsesStructuredProvider":
        load_env_file()
        api_key = os.getenv("OPENAI_API_KEY", "").strip()
        if not api_key:
            raise RuntimeError("OPENAI_API_KEY is required for the OpenAI provider")
        config = OpenAIProviderConfig(
            api_key=api_key,
            base_url=os.getenv("OPENAI_BASE_URL", "https://api.openai.com").rstrip("/"),
            organization=os.getenv("OPENAI_ORGANIZATION"),
            project=os.getenv("OPENAI_PROJECT"),
            timeout_seconds=float(os.getenv("OPENAI_TIMEOUT_SECONDS", "180")),
            request_retries=int(os.getenv("OPENAI_REQUEST_RETRIES", "2")),
            cost_per_1k_tokens=cost_per_1k_tokens,
        )
        return cls(config)

    def generate(
        self,
        stage_name: str,
        request: TopicRequest,
        context: dict[str, Any],
        model_name: str,
        validator_feedback: list[str] | None = None,
    ) -> StageGeneration:
        instructions, user_text, schema, max_output_tokens = self._build_stage_request(
            stage_name=stage_name,
            request=request,
            context=context,
            validator_feedback=validator_feedback,
        )
        body = {
            "model": model_name,
            "input": [
                {"role": "system", "content": [{"type": "input_text", "text": instructions}]},
                {"role": "user", "content": [{"type": "input_text", "text": user_text}]},
            ],
            "text": {
                "format": {
                    "type": "json_schema",
                    "name": f"{stage_name}_response",
                    "description": f"Structured output for {stage_name}",
                    "schema": schema,
                    "strict": True,
                }
            },
            "max_output_tokens": max_output_tokens,
        }
        if _supports_temperature(model_name):
            body["temperature"] = 0.2
        response = self._post_json(body)
        raw_text = self._extract_text(response)
        payload = _parse_json_payload(
            stage_name=stage_name,
            model_name=model_name,
            response_kind="generation",
            raw_text=raw_text,
            response=response,
        )
        usage = self._extract_usage(response, instructions, user_text, raw_text)
        prompt = f"{instructions}\n\nUSER:\n{user_text}"
        return StageGeneration(
            payload=payload,
            raw_text=raw_text,
            model_name=model_name,
            prompt=prompt,
            prompt_tokens=usage["prompt_tokens"],
            completion_tokens=usage["completion_tokens"],
            estimated_cost_usd=usage["estimated_cost_usd"],
        )

    def _post_json(self, body: dict[str, Any]) -> dict[str, Any]:
        endpoint = f"{self.config.base_url}/v1/responses"
        data = json.dumps(body).encode("utf-8")
        req = request.Request(endpoint, data=data, headers=self._headers(), method="POST")
        for attempt in range(self.config.request_retries + 1):
            try:
                with request.urlopen(req, timeout=self.config.timeout_seconds) as resp:
                    return json.loads(resp.read().decode("utf-8"))
            except error.HTTPError as exc:  # pragma: no cover - network path
                detail = exc.read().decode("utf-8", errors="replace")
                raise RuntimeError(f"OpenAI request failed with status {exc.code}: {detail}") from exc
            except (TimeoutError, socket.timeout) as exc:  # pragma: no cover - network path
                if attempt >= self.config.request_retries:
                    raise RuntimeError(
                        f"OpenAI request timed out after {self.config.timeout_seconds:g}s"
                    ) from exc
                time.sleep(min(2**attempt, 8))
            except error.URLError as exc:  # pragma: no cover - network path
                if attempt >= self.config.request_retries:
                    raise RuntimeError(f"OpenAI request failed: {exc.reason}") from exc
                time.sleep(min(2**attempt, 8))
        raise RuntimeError("OpenAI request failed")

    def _headers(self) -> dict[str, str]:
        headers = {
            "Authorization": f"Bearer {self.config.api_key}",
            "Content-Type": "application/json",
        }
        if self.config.organization:
            headers["OpenAI-Organization"] = self.config.organization
        if self.config.project:
            headers["OpenAI-Project"] = self.config.project
        return headers

    def _extract_text(self, response: dict[str, Any]) -> str:
        output_text = response.get("output_text")
        if isinstance(output_text, str) and output_text.strip():
            return output_text

        output = response.get("output", [])
        refusal_messages: list[str] = []
        text_parts: list[str] = []
        if isinstance(output, list):
            for item in output:
                if not isinstance(item, dict) or item.get("type") != "message":
                    continue
                for content in item.get("content", []):
                    if not isinstance(content, dict):
                        continue
                    content_type = content.get("type")
                    if content_type == "output_text":
                        text = str(content.get("text", "")).strip()
                        if text:
                            text_parts.append(text)
                    elif content_type == "refusal":
                        refusal = str(content.get("refusal", "")).strip()
                        if refusal:
                            refusal_messages.append(refusal)
        if refusal_messages:
            raise RuntimeError("OpenAI refused the request: " + " | ".join(refusal_messages))
        if text_parts:
            return "".join(text_parts)
        raise RuntimeError("OpenAI response did not include output text")

    def _extract_usage(
        self,
        response: dict[str, Any],
        prompt: str,
        user_text: str,
        raw_text: str,
    ) -> dict[str, float | int]:
        usage = response.get("usage", {})
        prompt_tokens = int(usage.get("input_tokens") or usage.get("prompt_tokens") or 0)
        completion_tokens = int(usage.get("output_tokens") or usage.get("completion_tokens") or 0)
        if not prompt_tokens or not completion_tokens:
            fallback = estimate_usage(f"{prompt}\n\n{user_text}", raw_text, self.config.cost_per_1k_tokens)
            prompt_tokens = prompt_tokens or fallback.prompt_tokens
            completion_tokens = completion_tokens or fallback.completion_tokens
            estimated_cost = fallback.estimated_cost_usd
        else:
            total_tokens = prompt_tokens + completion_tokens
            estimated_cost = round((total_tokens / 1000.0) * self.config.cost_per_1k_tokens, 6)
        return {
            "prompt_tokens": prompt_tokens,
            "completion_tokens": completion_tokens,
            "estimated_cost_usd": estimated_cost,
        }

    def _build_stage_request(
        self,
        stage_name: str,
        request: TopicRequest,
        context: dict[str, Any],
        validator_feedback: list[str] | None,
    ) -> tuple[str, str, dict[str, Any], int]:
        prompt = build_stage_prompt_request(stage_name, request, context, validator_feedback)
        return prompt.instructions, prompt.user_text, self._schema_for_stage(stage_name), prompt.max_output_tokens

    def _json_safe_context(self, context: dict[str, Any]) -> dict[str, Any]:
        return json_safe_context(context)

    def _schema_for_stage(self, stage_name: str) -> dict[str, Any]:
        if stage_name == "learning_plan":
            return self._learning_plan_schema()
        if stage_name == "slides":
            return self._slides_schema()
        if stage_name == "mcqs":
            return self._mcq_schema()
        if stage_name == "quiz":
            return self._quiz_schema()
        if stage_name == "package":
            return self._package_schema()
        return {"type": "object", "properties": {}, "required": [], "additionalProperties": False}

    def _learning_plan_schema(self) -> dict[str, Any]:
        return {
            "type": "object",
            "additionalProperties": False,
            "required": ["learning_objectives", "lesson_plan"],
            "properties": {
                "learning_objectives": {
                    "type": "array",
                    "minItems": 4,
                    "maxItems": 8,
                    "items": {
                        "type": "object",
                        "additionalProperties": False,
                        "required": ["id", "text", "taxonomy_level"],
                        "properties": {
                            "id": {"type": "string"},
                            "text": {"type": "string"},
                            "taxonomy_level": {
                                "type": "string",
                                "enum": ["remember", "understand", "apply", "analyze", "evaluate", "create"],
                            },
                        },
                    },
                },
                "lesson_plan": {
                    "type": "array",
                    "minItems": 4,
                    "maxItems": 8,
                    "items": {
                        "type": "object",
                        "additionalProperties": False,
                        "required": ["section", "linked_los", "duration_min"],
                        "properties": {
                            "section": {"type": "string"},
                            "linked_los": {
                                "type": "array",
                                "minItems": 1,
                                "items": {"type": "string"},
                            },
                            "duration_min": {"type": "integer", "minimum": 1},
                        },
                    },
                },
            },
        }

    def _slides_schema(self) -> dict[str, Any]:
        return {
            "type": "object",
            "additionalProperties": False,
            "required": ["slides"],
            "properties": {
                "slides": {
                    "type": "array",
                    "minItems": 1,
                    "maxItems": 8,
                    "items": {
                        "type": "object",
                        "additionalProperties": False,
                        "required": [
                            "slide_id",
                            "slide_type",
                            "title",
                            "linked_los",
                            "teaching_explanation",
                            "formulas",
                            "examples",
                            "misconceptions",
                            "checkpoints",
                        ],
                        "properties": {
                            "slide_id": {"type": "string"},
                            "slide_type": {
                                "type": "string",
                                "enum": ["overview", "concept", "worked_example", "checkpoint", "summary"],
                            },
                            "title": {"type": "string"},
                            "linked_los": {
                                "type": "array",
                                "items": {"type": "string"},
                            },
                            "teaching_explanation": {"type": "string"},
                            "formulas": {"type": "array", "maxItems": 3, "items": {"type": "string"}},
                            "examples": {"type": "array", "maxItems": 1, "items": {"type": "string"}},
                            "misconceptions": {
                                "type": "array",
                                "maxItems": 1,
                                "items": {"type": "string"},
                            },
                            "checkpoints": {
                                "type": "array",
                                "maxItems": 1,
                                "items": {"type": "string"},
                            },
                        },
                    },
                }
            },
        }

    def _mcq_schema(self) -> dict[str, Any]:
        return {
            "type": "object",
            "additionalProperties": False,
            "required": ["mcqs"],
            "properties": {
                "mcqs": {
                    "type": "array",
                    "minItems": 1,
                    "items": {
                        "type": "object",
                        "additionalProperties": False,
                        "required": [
                            "question",
                            "options",
                            "correct_option",
                            "explanation",
                            "linked_lo",
                            "difficulty",
                        ],
                        "properties": {
                            "question": {"type": "string"},
                            "options": {
                                "type": "array",
                                "minItems": 4,
                                "maxItems": 4,
                                "items": {"type": "string"},
                            },
                            "correct_option": {"type": "string", "enum": ["A", "B", "C", "D"]},
                            "explanation": {"type": "string"},
                            "linked_lo": {"type": "string"},
                            "difficulty": {"type": "string", "enum": ["easy", "medium", "hard"]},
                        },
                    },
                }
            },
        }

    def _quiz_schema(self) -> dict[str, Any]:
        return {
            "type": "object",
            "additionalProperties": False,
            "required": ["quiz"],
            "properties": {
                "quiz": {
                    "type": "array",
                    "minItems": 5,
                    "maxItems": 8,
                    "items": {
                        "type": "object",
                        "additionalProperties": False,
                        "required": ["question", "sample_answer", "difficulty", "linked_lo"],
                        "properties": {
                            "question": {"type": "string"},
                            "sample_answer": {"type": "string"},
                            "difficulty": {"type": "string", "enum": ["easy", "medium", "hard"]},
                            "linked_lo": {"type": ["string", "null"]},
                        },
                    },
                }
            },
        }

    def _package_schema(self) -> dict[str, Any]:
        return {
            "type": "object",
            "additionalProperties": False,
            "required": ["learning_objectives", "lesson_plan", "slides", "mcqs", "quiz", "metadata"],
            "properties": {
                "learning_objectives": {"type": "array"},
                "lesson_plan": {"type": "array"},
                "slides": {"type": "array"},
                "mcqs": {"type": "array"},
                "quiz": {"type": "array"},
                "metadata": {
                    "type": "object",
                    "additionalProperties": False,
                    "required": ["topic", "estimated_duration", "difficulty", "model_trace", "schema_version"],
                    "properties": {
                        "topic": {"type": "string"},
                        "estimated_duration": {"type": "string"},
                        "difficulty": {"type": "string", "enum": ["easy", "medium", "hard"]},
                        "model_trace": {"type": "object"},
                        "schema_version": {"type": "string"},
                    },
                },
            },
        }


class OpenAIStageValidator:
    def __init__(self, config: OpenAIProviderConfig) -> None:
        self.config = config

    @classmethod
    def from_env(cls, cost_per_1k_tokens: float = 0.0) -> "OpenAIStageValidator":
        load_env_file()
        api_key = os.getenv("OPENAI_API_KEY", "").strip()
        if not api_key:
            raise RuntimeError("OPENAI_API_KEY is required for the OpenAI validator")
        config = OpenAIProviderConfig(
            api_key=api_key,
            base_url=os.getenv("OPENAI_BASE_URL", "https://api.openai.com").rstrip("/"),
            organization=os.getenv("OPENAI_ORGANIZATION"),
            project=os.getenv("OPENAI_PROJECT"),
            timeout_seconds=float(os.getenv("OPENAI_TIMEOUT_SECONDS", "180")),
            request_retries=int(os.getenv("OPENAI_REQUEST_RETRIES", "2")),
            cost_per_1k_tokens=cost_per_1k_tokens,
        )
        return cls(config)

    def review(
        self,
        stage_name: str,
        request: TopicRequest,
        payload: dict[str, Any],
        context: dict[str, Any],
        model_name: str,
        issues: list[str] | None = None,
        escalated: bool = False,
    ) -> LLMValidationResult:
        instructions, user_text, schema, max_output_tokens = self._build_review_request(
            stage_name=stage_name,
            request=request,
            payload=payload,
            context=context,
            issues=issues,
            escalated=escalated,
        )
        body = {
            "model": model_name,
            "input": [
                {"role": "system", "content": [{"type": "input_text", "text": instructions}]},
                {"role": "user", "content": [{"type": "input_text", "text": user_text}]},
            ],
            "text": {
                "format": {
                    "type": "json_schema",
                    "name": f"{stage_name}_validation",
                    "description": f"Validation review for {stage_name}",
                    "schema": schema,
                    "strict": True,
                }
            },
            "max_output_tokens": max_output_tokens,
        }
        if _supports_temperature(model_name):
            body["temperature"] = 0.0
        response = self._post_json(body)
        raw_text = self._extract_text(response)
        payload_out = _parse_json_payload(
            stage_name=stage_name,
            model_name=model_name,
            response_kind="validation",
            raw_text=raw_text,
            response=response,
        )
        usage = self._extract_usage(response, instructions, user_text, raw_text)
        prompt = f"{instructions}\n\nUSER:\n{user_text}"
        return LLMValidationResult(
            needs_revision=bool(payload_out.get("needs_revision", False)),
            severity=str(payload_out.get("severity", "low")).strip().lower(),
            issues=[str(item).strip() for item in payload_out.get("issues", []) if str(item).strip()],
            summary=str(payload_out.get("summary", "")).strip(),
            model_name=model_name,
            prompt=prompt,
            raw_text=raw_text,
            prompt_tokens=usage["prompt_tokens"],
            completion_tokens=usage["completion_tokens"],
            estimated_cost_usd=usage["estimated_cost_usd"],
            escalated=escalated,
        )

    def _post_json(self, body: dict[str, Any]) -> dict[str, Any]:
        endpoint = f"{self.config.base_url}/v1/responses"
        data = json.dumps(body).encode("utf-8")
        req = request.Request(endpoint, data=data, headers=self._headers(), method="POST")
        for attempt in range(self.config.request_retries + 1):
            try:
                with request.urlopen(req, timeout=self.config.timeout_seconds) as resp:
                    return json.loads(resp.read().decode("utf-8"))
            except error.HTTPError as exc:  # pragma: no cover - network path
                detail = exc.read().decode("utf-8", errors="replace")
                raise RuntimeError(f"OpenAI validator request failed with status {exc.code}: {detail}") from exc
            except (TimeoutError, socket.timeout) as exc:  # pragma: no cover - network path
                if attempt >= self.config.request_retries:
                    raise RuntimeError(
                        f"OpenAI validator request timed out after {self.config.timeout_seconds:g}s"
                    ) from exc
                time.sleep(min(2**attempt, 8))
            except error.URLError as exc:  # pragma: no cover - network path
                if attempt >= self.config.request_retries:
                    raise RuntimeError(f"OpenAI validator request failed: {exc.reason}") from exc
                time.sleep(min(2**attempt, 8))
        raise RuntimeError("OpenAI validator request failed")

    def _headers(self) -> dict[str, str]:
        headers = {
            "Authorization": f"Bearer {self.config.api_key}",
            "Content-Type": "application/json",
        }
        if self.config.organization:
            headers["OpenAI-Organization"] = self.config.organization
        if self.config.project:
            headers["OpenAI-Project"] = self.config.project
        return headers

    def _extract_text(self, response: dict[str, Any]) -> str:
        output_text = response.get("output_text")
        if isinstance(output_text, str) and output_text.strip():
            return output_text
        output = response.get("output", [])
        if isinstance(output, list):
            for item in output:
                if not isinstance(item, dict) or item.get("type") != "message":
                    continue
                for content in item.get("content", []):
                    if not isinstance(content, dict):
                        continue
                    if content.get("type") == "output_text":
                        text = str(content.get("text", "")).strip()
                        if text:
                            return text
                    if content.get("type") == "refusal":
                        refusal = str(content.get("refusal", "")).strip()
                        if refusal:
                            raise RuntimeError("OpenAI validator refused the request: " + refusal)
        raise RuntimeError("OpenAI validator response did not include output text")

    def _extract_usage(
        self,
        response: dict[str, Any],
        prompt: str,
        user_text: str,
        raw_text: str,
    ) -> dict[str, float | int]:
        usage = response.get("usage", {})
        prompt_tokens = int(usage.get("input_tokens") or usage.get("prompt_tokens") or 0)
        completion_tokens = int(usage.get("output_tokens") or usage.get("completion_tokens") or 0)
        if not prompt_tokens or not completion_tokens:
            fallback = estimate_usage(f"{prompt}\n\n{user_text}", raw_text, self.config.cost_per_1k_tokens)
            prompt_tokens = prompt_tokens or fallback.prompt_tokens
            completion_tokens = completion_tokens or fallback.completion_tokens
            estimated_cost = fallback.estimated_cost_usd
        else:
            total_tokens = prompt_tokens + completion_tokens
            estimated_cost = round((total_tokens / 1000.0) * self.config.cost_per_1k_tokens, 6)
        return {
            "prompt_tokens": prompt_tokens,
            "completion_tokens": completion_tokens,
            "estimated_cost_usd": estimated_cost,
        }

    def _build_review_request(
        self,
        stage_name: str,
        request: TopicRequest,
        payload: dict[str, Any],
        context: dict[str, Any],
        issues: list[str] | None,
        escalated: bool,
    ) -> tuple[str, str, dict[str, Any], int]:
        prompt = build_review_prompt_request(stage_name, request, payload, context, issues, escalated)
        return prompt.instructions, prompt.user_text, self._validation_schema(), prompt.max_output_tokens

    def _json_safe_context(self, context: dict[str, Any]) -> dict[str, Any]:
        return json_safe_context(context)

    def _validation_schema(self) -> dict[str, Any]:
        return {
            "type": "object",
            "additionalProperties": False,
            "required": ["needs_revision", "severity", "issues", "summary"],
            "properties": {
                "needs_revision": {"type": "boolean"},
                "severity": {"type": "string", "enum": ["low", "medium", "high"]},
                "issues": {
                    "type": "array",
                    "items": {"type": "string"},
                },
                "summary": {"type": "string"},
            },
        }

    def _post_json(self, body: dict[str, Any]) -> dict[str, Any]:
        endpoint = f"{self.config.base_url}/v1/responses"
        data = json.dumps(body).encode("utf-8")
        req = request.Request(endpoint, data=data, headers=self._headers(), method="POST")
        for attempt in range(self.config.request_retries + 1):
            try:
                with request.urlopen(req, timeout=self.config.timeout_seconds) as resp:
                    return json.loads(resp.read().decode("utf-8"))
            except error.HTTPError as exc:  # pragma: no cover - network path
                detail = exc.read().decode("utf-8", errors="replace")
                raise RuntimeError(f"OpenAI request failed with status {exc.code}: {detail}") from exc
            except (TimeoutError, socket.timeout) as exc:  # pragma: no cover - network path
                if attempt >= self.config.request_retries:
                    raise RuntimeError(
                        f"OpenAI request timed out after {self.config.timeout_seconds:g}s"
                    ) from exc
                time.sleep(min(2**attempt, 8))
            except error.URLError as exc:  # pragma: no cover - network path
                if attempt >= self.config.request_retries:
                    raise RuntimeError(f"OpenAI request failed: {exc.reason}") from exc
                time.sleep(min(2**attempt, 8))
        raise RuntimeError("OpenAI request failed")

    def _headers(self) -> dict[str, str]:
        headers = {
            "Authorization": f"Bearer {self.config.api_key}",
            "Content-Type": "application/json",
        }
        if self.config.organization:
            headers["OpenAI-Organization"] = self.config.organization
        if self.config.project:
            headers["OpenAI-Project"] = self.config.project
        return headers

    def _extract_text(self, response: dict[str, Any]) -> str:
        output_text = response.get("output_text")
        if isinstance(output_text, str) and output_text.strip():
            return output_text

        output = response.get("output", [])
        refusal_messages: list[str] = []
        text_parts: list[str] = []
        if isinstance(output, list):
            for item in output:
                if not isinstance(item, dict) or item.get("type") != "message":
                    continue
                for content in item.get("content", []):
                    if not isinstance(content, dict):
                        continue
                    content_type = content.get("type")
                    if content_type == "output_text":
                        text = str(content.get("text", "")).strip()
                        if text:
                            text_parts.append(text)
                    elif content_type == "refusal":
                        refusal = str(content.get("refusal", "")).strip()
                        if refusal:
                            refusal_messages.append(refusal)
        if refusal_messages:
            raise RuntimeError("OpenAI refused the request: " + " | ".join(refusal_messages))
        if text_parts:
            return "".join(text_parts)
        raise RuntimeError("OpenAI response did not include output text")

    def _extract_usage(
        self,
        response: dict[str, Any],
        prompt: str,
        user_text: str,
        raw_text: str,
    ) -> dict[str, float | int]:
        usage = response.get("usage", {})
        prompt_tokens = int(usage.get("input_tokens") or usage.get("prompt_tokens") or 0)
        completion_tokens = int(usage.get("output_tokens") or usage.get("completion_tokens") or 0)
        if not prompt_tokens or not completion_tokens:
            fallback = estimate_usage(f"{prompt}\n\n{user_text}", raw_text, self.config.cost_per_1k_tokens)
            prompt_tokens = prompt_tokens or fallback.prompt_tokens
            completion_tokens = completion_tokens or fallback.completion_tokens
            estimated_cost = fallback.estimated_cost_usd
        else:
            total_tokens = prompt_tokens + completion_tokens
            estimated_cost = round((total_tokens / 1000.0) * self.config.cost_per_1k_tokens, 6)
        return {
            "prompt_tokens": prompt_tokens,
            "completion_tokens": completion_tokens,
            "estimated_cost_usd": estimated_cost,
        }

    def _build_stage_request(
        self,
        stage_name: str,
        request: TopicRequest,
        context: dict[str, Any],
        validator_feedback: list[str] | None,
    ) -> tuple[str, str, dict[str, Any], int]:
        prompt = build_stage_prompt_request(stage_name, request, context, validator_feedback)
        return prompt.instructions, prompt.user_text, self._schema_for_stage(stage_name), prompt.max_output_tokens

    def _json_safe_context(self, context: dict[str, Any]) -> dict[str, Any]:
        return json_safe_context(context)

    def _schema_for_stage(self, stage_name: str) -> dict[str, Any]:
        if stage_name == "learning_plan":
            return self._learning_plan_schema()
        if stage_name == "slides":
            return self._slides_schema()
        if stage_name == "mcqs":
            return self._mcq_schema()
        if stage_name == "quiz":
            return self._quiz_schema()
        if stage_name == "package":
            return self._package_schema()
        return {"type": "object", "properties": {}, "required": [], "additionalProperties": False}

    def _learning_plan_schema(self) -> dict[str, Any]:
        return {
            "type": "object",
            "additionalProperties": False,
            "required": ["learning_objectives", "lesson_plan"],
            "properties": {
                "learning_objectives": {
                    "type": "array",
                    "minItems": 4,
                    "maxItems": 8,
                    "items": {
                        "type": "object",
                        "additionalProperties": False,
                        "required": ["id", "text", "taxonomy_level"],
                        "properties": {
                            "id": {"type": "string"},
                            "text": {"type": "string"},
                            "taxonomy_level": {
                                "type": "string",
                                "enum": ["remember", "understand", "apply", "analyze", "evaluate", "create"],
                            },
                        },
                    },
                },
                "lesson_plan": {
                    "type": "array",
                    "minItems": 4,
                    "maxItems": 8,
                    "items": {
                        "type": "object",
                        "additionalProperties": False,
                        "required": ["section", "linked_los", "duration_min"],
                        "properties": {
                            "section": {"type": "string"},
                            "linked_los": {
                                "type": "array",
                                "minItems": 1,
                                "items": {"type": "string"},
                            },
                            "duration_min": {"type": "integer", "minimum": 1},
                        },
                    },
                },
            },
        }

    def _slides_schema(self) -> dict[str, Any]:
        return {
            "type": "object",
            "additionalProperties": False,
            "required": ["slides"],
            "properties": {
                "slides": {
                    "type": "array",
                    "minItems": 1,
                    "maxItems": 8,
                    "items": {
                        "type": "object",
                        "additionalProperties": False,
                        "required": [
                            "slide_id",
                            "slide_type",
                            "title",
                            "linked_los",
                            "teaching_explanation",
                            "formulas",
                            "examples",
                            "misconceptions",
                            "checkpoints",
                        ],
                        "properties": {
                            "slide_id": {"type": "string"},
                            "slide_type": {
                                "type": "string",
                                "enum": ["overview", "concept", "worked_example", "checkpoint", "summary"],
                            },
                            "title": {"type": "string"},
                            "linked_los": {
                                "type": "array",
                                "items": {"type": "string"},
                            },
                            "teaching_explanation": {"type": "string"},
                            "formulas": {"type": "array", "maxItems": 3, "items": {"type": "string"}},
                            "examples": {"type": "array", "maxItems": 1, "items": {"type": "string"}},
                            "misconceptions": {
                                "type": "array",
                                "maxItems": 1,
                                "items": {"type": "string"},
                            },
                            "checkpoints": {
                                "type": "array",
                                "maxItems": 1,
                                "items": {"type": "string"},
                            },
                        },
                    },
                }
            },
        }

    def _mcq_schema(self) -> dict[str, Any]:
        return {
            "type": "object",
            "additionalProperties": False,
            "required": ["mcqs"],
            "properties": {
                "mcqs": {
                    "type": "array",
                    "minItems": 1,
                    "items": {
                        "type": "object",
                        "additionalProperties": False,
                        "required": [
                            "question",
                            "options",
                            "correct_option",
                            "explanation",
                            "linked_lo",
                            "difficulty",
                        ],
                        "properties": {
                            "question": {"type": "string"},
                            "options": {
                                "type": "array",
                                "minItems": 4,
                                "maxItems": 4,
                                "items": {"type": "string"},
                            },
                            "correct_option": {"type": "string", "enum": ["A", "B", "C", "D"]},
                            "explanation": {"type": "string"},
                            "linked_lo": {"type": "string"},
                            "difficulty": {"type": "string", "enum": ["easy", "medium", "hard"]},
                        },
                    },
                }
            },
        }

    def _quiz_schema(self) -> dict[str, Any]:
        return {
            "type": "object",
            "additionalProperties": False,
            "required": ["quiz"],
            "properties": {
                "quiz": {
                    "type": "array",
                    "minItems": 5,
                    "maxItems": 8,
                    "items": {
                        "type": "object",
                        "additionalProperties": False,
                        "required": ["question", "sample_answer", "difficulty", "linked_lo"],
                        "properties": {
                            "question": {"type": "string"},
                            "sample_answer": {"type": "string"},
                            "difficulty": {"type": "string", "enum": ["easy", "medium", "hard"]},
                            "linked_lo": {"type": ["string", "null"]},
                        },
                    },
                }
            },
        }

    def _package_schema(self) -> dict[str, Any]:
        return {
            "type": "object",
            "additionalProperties": False,
            "required": ["learning_objectives", "lesson_plan", "slides", "mcqs", "quiz", "metadata"],
            "properties": {
                "learning_objectives": {"type": "array"},
                "lesson_plan": {"type": "array"},
                "slides": {"type": "array"},
                "mcqs": {"type": "array"},
                "quiz": {"type": "array"},
                "metadata": {
                    "type": "object",
                    "additionalProperties": False,
                    "required": ["topic", "estimated_duration", "difficulty", "model_trace", "schema_version"],
                    "properties": {
                        "topic": {"type": "string"},
                        "estimated_duration": {"type": "string"},
                        "difficulty": {"type": "string", "enum": ["easy", "medium", "hard"]},
                        "model_trace": {"type": "object"},
                        "schema_version": {"type": "string"},
                    },
                },
            },
        }


class DeterministicStructuredProvider:
    def __init__(self, cost_per_1k_tokens: float = 0.0) -> None:
        self.cost_per_1k_tokens = cost_per_1k_tokens

    def generate(
        self,
        stage_name: str,
        request: TopicRequest,
        context: dict[str, Any],
        model_name: str,
        validator_feedback: list[str] | None = None,
    ) -> StageGeneration:
        prompt = self._build_prompt(stage_name, request, context, validator_feedback)
        if stage_name == "learning_plan":
            payload = self._generate_learning_plan(request)
        elif stage_name == "slides":
            payload = self._generate_slides(request, context)
        elif stage_name == "mcqs":
            payload = self._generate_mcqs(request, context)
        elif stage_name == "quiz":
            payload = self._generate_quiz(request, context)
        elif stage_name == "package":
            payload = self._generate_package(context)
        else:
            payload = {}
        raw_text = str(payload)
        usage = estimate_usage(prompt, raw_text, self.cost_per_1k_tokens)
        return StageGeneration(
            payload=payload,
            raw_text=raw_text,
            model_name=model_name,
            prompt=prompt,
            prompt_tokens=usage.prompt_tokens,
            completion_tokens=usage.completion_tokens,
            estimated_cost_usd=usage.estimated_cost_usd,
        )

    def _build_prompt(
        self,
        stage_name: str,
        request: TopicRequest,
        context: dict[str, Any],
        validator_feedback: list[str] | None,
    ) -> str:
        feedback = "; ".join(validator_feedback or []) or "none"
        return (
            f"stage={stage_name}; topic={request.topic}; subtopics={','.join(request.subtopics)}; "
            f"audience={request.target_audience}; feedback={feedback}; context_keys={sorted(context.keys())}"
        )

    def _generate_learning_plan(self, request: TopicRequest) -> dict[str, Any]:
        subtopics = request.subtopics or [request.topic]
        count = min(8, max(4, len(subtopics)))
        taxonomy_cycle = ["understand", "apply", "analyze", "evaluate", "remember", "create"]
        learning_objectives = []
        for index in range(count):
            label = subtopics[index % len(subtopics)]
            learning_objectives.append(
                {
                    "id": f"LO{index + 1}",
                    "text": f"Explain {label.lower()} in the context of {request.topic.lower()}",
                    "taxonomy_level": taxonomy_cycle[index % len(taxonomy_cycle)],
                }
            )
        lesson_plan = [
            {
                "section": "Introduction and framing",
                "linked_los": [learning_objectives[0]["id"]],
                "duration_min": 10,
            }
        ]
        for index, objective in enumerate(learning_objectives[1:], start=2):
            lesson_plan.append(
                {
                    "section": f"Core concept {index}",
                    "linked_los": [objective["id"]],
                    "duration_min": 10,
                }
            )
        lesson_plan.append(
            {
                "section": "Recap and application",
                "linked_los": [learning_objectives[-1]["id"]],
                "duration_min": 15,
            }
        )
        return {"learning_objectives": learning_objectives, "lesson_plan": lesson_plan}

    def _generate_slides(self, request: TopicRequest, context: dict[str, Any]) -> dict[str, Any]:
        los = context.get("learning_objectives", [])
        slides = []
        lo_ids = [lo["id"] for lo in los if isinstance(lo, dict) and lo.get("id")]
        slides.append(
            {
                "slide_id": "S1",
                "slide_type": "overview",
                "title": f"{request.topic}: learning path",
                "linked_los": lo_ids,
                "teaching_explanation": (
                    f"This overview frames {request.topic} as a self-paced sequence from prerequisites "
                    "to core operations, conceptual interpretation, and engineering application."
                ),
                "formulas": [],
                "examples": [f"Preview how {request.topic} appears in engineering calculations."],
                "misconceptions": ["Do not treat the topic as disconnected procedures; track the learning arc."],
                "checkpoints": ["Identify which learning objective each later slide supports."],
            }
        )
        for index, lo in enumerate(los, start=1):
            slides.append(
                {
                    "slide_id": f"S{index * 2}",
                    "slide_type": "concept",
                    "title": f"{request.topic}: {lo['text']} - framing",
                    "linked_los": [lo["id"]],
                    "teaching_explanation": (
                        f"Define the core idea behind {lo['text']} and connect it to "
                        f"{request.target_audience}."
                    ),
                    "formulas": [],
                    "examples": [f"Mini-example that introduces {lo['text']}."],
                    "misconceptions": [f"Clarify a common misconception about {lo['text']}."],
                    "checkpoints": [f"Explain why {lo['id']} matters in this topic."],
                }
            )
            slides.append(
                {
                    "slide_id": f"S{index * 2 + 1}",
                    "slide_type": "worked_example",
                    "title": f"{request.topic}: {lo['text']} - application",
                    "linked_los": [lo["id"]],
                    "teaching_explanation": (
                        f"Show how {lo['text']} applies in a realistic engineering-style scenario "
                        "and contrast it with the prior concept to avoid repetition."
                    ),
                    "formulas": [],
                    "examples": [f"Worked mini-example applying {lo['text']}."],
                    "misconceptions": [f"Avoid applying {lo['text']} without checking assumptions."],
                    "checkpoints": [f"Solve a short practice step for {lo['id']}."],
                }
            )
        return {"slides": slides}

    def _generate_mcqs(self, request: TopicRequest, context: dict[str, Any]) -> dict[str, Any]:
        los = context.get("learning_objectives", [])
        slides = context.get("slides", [])
        mcqs = []
        for index, lo in enumerate(los, start=1):
            slide = slides[min(index - 1, len(slides) - 1)] if slides else {"title": request.topic}
            mcqs.append(
                {
                    "question": f"Which idea best matches {slide['title']}?",
                    "options": [
                        f"Accurate explanation of {lo['id']}",
                        "Partially correct but incomplete",
                        "Common misconception",
                        "Irrelevant statement",
                    ],
                    "correct_option": "A",
                    "explanation": f"{lo['text']} aligns with {lo['id']}.",
                    "linked_lo": lo["id"],
                    "difficulty": "medium" if index % 2 else "hard",
                }
            )
        return {"mcqs": mcqs}

    def _generate_quiz(self, request: TopicRequest, context: dict[str, Any]) -> dict[str, Any]:
        los = context.get("learning_objectives", []) or [{"id": "LO1", "text": request.topic}]
        quiz = []
        difficulties = ["easy", "medium", "hard"]
        for index in range(5):
            lo = los[index % len(los)]
            quiz.append(
                {
                    "question": f"Explain {lo['text']} in one or two sentences.",
                    "sample_answer": f"A concise answer connecting {lo['id']} to the topic.",
                    "difficulty": difficulties[index % len(difficulties)],
                    "linked_lo": lo["id"],
                }
            )
        return {"quiz": quiz}

    def _generate_package(self, context: dict[str, Any]) -> dict[str, Any]:
        return {
            "learning_objectives": context.get("learning_objectives", []),
            "lesson_plan": context.get("lesson_plan", []),
            "slides": context.get("slides", []),
            "mcqs": context.get("mcqs", []),
            "quiz": context.get("quiz", []),
            "metadata": context.get("metadata", {}),
        }


class NoOpLLMStageValidator:
    def review(
        self,
        stage_name: str,
        request: TopicRequest,
        payload: dict[str, Any],
        context: dict[str, Any],
        model_name: str,
        issues: list[str] | None = None,
        escalated: bool = False,
    ) -> LLMValidationResult:
        prompt = f"noop-validator stage={stage_name}; model={model_name}; escalated={escalated}"
        return LLMValidationResult(
            needs_revision=False,
            severity="low",
            issues=[],
            summary="no-op validator",
            model_name=model_name,
            prompt=prompt,
            raw_text="{}",
            prompt_tokens=0,
            completion_tokens=0,
            estimated_cost_usd=0.0,
            escalated=escalated,
        )


def build_default_provider(cost_per_1k_tokens: float = 0.0) -> StructuredProvider:
    load_env_file()
    provider_mode = os.getenv("OPENAI_PROVIDER", "auto").strip().lower()
    if provider_mode in {"deterministic", "stub", "mock"}:
        return DeterministicStructuredProvider(cost_per_1k_tokens)
    if os.getenv("OPENAI_API_KEY", "").strip():
        return OpenAIResponsesStructuredProvider.from_env(cost_per_1k_tokens=cost_per_1k_tokens)
    return DeterministicStructuredProvider(cost_per_1k_tokens)


def build_default_llm_validator(cost_per_1k_tokens: float = 0.0) -> LLMStageValidator:
    load_env_file()
    validator_mode = os.getenv("OPENAI_VALIDATOR_PROVIDER", "auto").strip().lower()
    if validator_mode in {"noop", "deterministic", "stub", "mock", "off"}:
        return NoOpLLMStageValidator()
    if os.getenv("OPENAI_API_KEY", "").strip():
        return OpenAIStageValidator.from_env(cost_per_1k_tokens=cost_per_1k_tokens)
    return NoOpLLMStageValidator()


def _supports_temperature(model_name: str) -> bool:
    normalized = model_name.strip().lower()
    return not (
        normalized.startswith("gpt-5-mini")
        or normalized.startswith("gpt-5-nano")
        or "-mini-" in normalized
        or "-nano-" in normalized
    )
