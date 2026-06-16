from __future__ import annotations

import csv
import json
from io import StringIO
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .models import StageCheckpoint


PRICING_SOURCE_URL = "https://developers.openai.com/api/docs/pricing"


@dataclass(frozen=True, slots=True)
class ModelTokenRate:
    input_per_1m_usd: float
    output_per_1m_usd: float


# Standard API rates from the official OpenAI pricing page, expressed per 1M tokens.
# Add/update entries here only from the official pricing source above.
MODEL_TOKEN_RATES: dict[str, ModelTokenRate] = {
    "gpt-5.2": ModelTokenRate(input_per_1m_usd=1.75, output_per_1m_usd=14.00),
    "gpt-5.2-pro": ModelTokenRate(input_per_1m_usd=21.00, output_per_1m_usd=168.00),
    "gpt-5.1": ModelTokenRate(input_per_1m_usd=1.25, output_per_1m_usd=10.00),
    "gpt-5": ModelTokenRate(input_per_1m_usd=1.25, output_per_1m_usd=10.00),
    "gpt-5-mini": ModelTokenRate(input_per_1m_usd=0.25, output_per_1m_usd=2.00),
    "gpt-5-nano": ModelTokenRate(input_per_1m_usd=0.05, output_per_1m_usd=0.40),
    "gpt-5-pro": ModelTokenRate(input_per_1m_usd=15.00, output_per_1m_usd=120.00),
    "gpt-5.4": ModelTokenRate(input_per_1m_usd=2.50, output_per_1m_usd=15.00),
    "gpt-5.4-mini": ModelTokenRate(input_per_1m_usd=0.75, output_per_1m_usd=4.50),
    "gpt-5.4-nano": ModelTokenRate(input_per_1m_usd=0.20, output_per_1m_usd=1.25),
    "gpt-5.5": ModelTokenRate(input_per_1m_usd=5.00, output_per_1m_usd=30.00),
    "gpt-5.5-pro": ModelTokenRate(input_per_1m_usd=30.00, output_per_1m_usd=180.00),
    "gpt-4.1": ModelTokenRate(input_per_1m_usd=2.00, output_per_1m_usd=8.00),
    "gpt-4.1-mini": ModelTokenRate(input_per_1m_usd=0.40, output_per_1m_usd=1.60),
    "gpt-4.1-nano": ModelTokenRate(input_per_1m_usd=0.10, output_per_1m_usd=0.40),
    "gpt-4o": ModelTokenRate(input_per_1m_usd=2.50, output_per_1m_usd=10.00),
    "gpt-4o-mini": ModelTokenRate(input_per_1m_usd=0.15, output_per_1m_usd=0.60),
    "o4-mini": ModelTokenRate(input_per_1m_usd=1.10, output_per_1m_usd=4.40),
    "o3": ModelTokenRate(input_per_1m_usd=2.00, output_per_1m_usd=8.00),
    "o3-mini": ModelTokenRate(input_per_1m_usd=1.10, output_per_1m_usd=4.40),
    "o3-pro": ModelTokenRate(input_per_1m_usd=20.00, output_per_1m_usd=80.00),
    "o1": ModelTokenRate(input_per_1m_usd=15.00, output_per_1m_usd=60.00),
    "o1-mini": ModelTokenRate(input_per_1m_usd=1.10, output_per_1m_usd=4.40),
    "o1-pro": ModelTokenRate(input_per_1m_usd=150.00, output_per_1m_usd=600.00),
    "gpt-4o-2024-05-13": ModelTokenRate(input_per_1m_usd=5.00, output_per_1m_usd=15.00),
    "gpt-4-turbo-2024-04-09": ModelTokenRate(input_per_1m_usd=10.00, output_per_1m_usd=30.00),
    "gpt-4-0125-preview": ModelTokenRate(input_per_1m_usd=10.00, output_per_1m_usd=30.00),
    "gpt-4-1106-preview": ModelTokenRate(input_per_1m_usd=10.00, output_per_1m_usd=30.00),
    "gpt-4-1106-vision-preview": ModelTokenRate(input_per_1m_usd=10.00, output_per_1m_usd=30.00),
    "gpt-4-0613": ModelTokenRate(input_per_1m_usd=30.00, output_per_1m_usd=60.00),
    "gpt-4-0314": ModelTokenRate(input_per_1m_usd=30.00, output_per_1m_usd=60.00),
    "gpt-4-32k": ModelTokenRate(input_per_1m_usd=60.00, output_per_1m_usd=120.00),
    "gpt-3.5-turbo": ModelTokenRate(input_per_1m_usd=0.50, output_per_1m_usd=1.50),
    "gpt-3.5-turbo-0125": ModelTokenRate(input_per_1m_usd=0.50, output_per_1m_usd=1.50),
    "gpt-3.5-turbo-1106": ModelTokenRate(input_per_1m_usd=1.00, output_per_1m_usd=2.00),
    "gpt-3.5-turbo-0613": ModelTokenRate(input_per_1m_usd=1.50, output_per_1m_usd=2.00),
    "gpt-3.5-0301": ModelTokenRate(input_per_1m_usd=1.50, output_per_1m_usd=2.00),
    "gpt-3.5-turbo-instruct": ModelTokenRate(input_per_1m_usd=1.50, output_per_1m_usd=2.00),
    "gpt-3.5-turbo-16k-0613": ModelTokenRate(input_per_1m_usd=3.00, output_per_1m_usd=4.00),
    "davinci-002": ModelTokenRate(input_per_1m_usd=2.00, output_per_1m_usd=2.00),
    "babbage-002": ModelTokenRate(input_per_1m_usd=0.40, output_per_1m_usd=0.40),
    "chat-latest": ModelTokenRate(input_per_1m_usd=5.00, output_per_1m_usd=30.00),
    "gpt-5.3-codex": ModelTokenRate(input_per_1m_usd=1.75, output_per_1m_usd=14.00),
}


def build_run_cost_record(job_id: str, checkpoints: list[StageCheckpoint]) -> dict[str, Any]:
    stage_costs: list[dict[str, Any]] = []
    line_items: list[dict[str, Any]] = []
    missing_rates: set[str] = set()
    total_cost_usd = 0.0

    for checkpoint in checkpoints:
        generation_item = _cost_line_item(
            job_id=job_id,
            stage_name=checkpoint.stage_name,
            usage_type="generation",
            model_name=checkpoint.model_name,
            input_tokens=checkpoint.metrics.prompt_tokens,
            output_tokens=checkpoint.metrics.completion_tokens,
            missing_rates=missing_rates,
        )
        validator_item = _cost_line_item(
            job_id=job_id,
            stage_name=checkpoint.stage_name,
            usage_type="validator",
            model_name=checkpoint.metrics.validator_model,
            input_tokens=checkpoint.metrics.validator_prompt_tokens,
            output_tokens=checkpoint.metrics.validator_completion_tokens,
            missing_rates=missing_rates,
        )
        line_items.extend(item for item in (generation_item, validator_item) if item is not None)
        generation_cost = generation_item["total_cost_usd"] if generation_item else 0.0
        validator_cost = validator_item["total_cost_usd"] if validator_item else 0.0
        stage_total = generation_cost + validator_cost
        total_cost_usd += stage_total
        stage_costs.append(
            {
                "stage_name": checkpoint.stage_name,
                "model_name": checkpoint.model_name,
                "prompt_tokens": checkpoint.metrics.prompt_tokens,
                "completion_tokens": checkpoint.metrics.completion_tokens,
                "generation_input_cost_usd": generation_item["input_cost_usd"] if generation_item else 0.0,
                "generation_output_cost_usd": generation_item["output_cost_usd"] if generation_item else 0.0,
                "generation_cost_usd": round(generation_cost, 8),
                "validator_model": checkpoint.metrics.validator_model,
                "validator_prompt_tokens": checkpoint.metrics.validator_prompt_tokens,
                "validator_completion_tokens": checkpoint.metrics.validator_completion_tokens,
                "validator_input_cost_usd": validator_item["input_cost_usd"] if validator_item else 0.0,
                "validator_output_cost_usd": validator_item["output_cost_usd"] if validator_item else 0.0,
                "validator_cost_usd": round(validator_cost, 8),
                "stage_cost_usd": round(stage_total, 8),
            }
        )

    missing = sorted(model for model in missing_rates if model != "code")
    return {
        "job_id": job_id,
        "timestamp_utc": datetime.now(timezone.utc).isoformat(),
        "cost_per_run_usd": round(total_cost_usd, 8),
        "cost_status": "partial_missing_rates" if missing else "complete",
        "missing_model_rates": missing,
        "pricing_source_url": PRICING_SOURCE_URL,
        "pricing_basis": "standard API text token rates per 1M tokens",
        "breakdown": line_items,
        "stages": stage_costs,
    }


def write_cost_artifacts(output_root: str | Path, job_id: str, record: dict[str, Any]) -> None:
    root = Path(output_root)
    job_dir = root / job_id
    job_dir.mkdir(parents=True, exist_ok=True)
    (job_dir / "cost_per_run.json").write_text(
        json.dumps(record, sort_keys=True, indent=2, ensure_ascii=False),
        encoding="utf-8",
    )
    _write_breakdown_sheet(job_dir / "cost_breakdown.csv", record["breakdown"])
    _append_cost_sheet(root / "cost_per_run.csv", record)
    _append_breakdown_sheet(root / "cost_breakdown.csv", record["timestamp_utc"], record["breakdown"])


def render_cost_breakdown_csv(record: dict[str, Any]) -> str:
    buffer = StringIO()
    writer = csv.DictWriter(buffer, fieldnames=_breakdown_fieldnames(include_timestamp=False))
    writer.writeheader()
    for item in record["breakdown"]:
        writer.writerow(_breakdown_row(item))
    return buffer.getvalue()


def _cost_line_item(
    job_id: str,
    stage_name: str,
    usage_type: str,
    model_name: str | None,
    input_tokens: int,
    output_tokens: int,
    missing_rates: set[str],
) -> dict[str, Any] | None:
    if not model_name or model_name == "code" or (input_tokens == 0 and output_tokens == 0):
        return None
    rate = MODEL_TOKEN_RATES.get(model_name)
    if rate is None:
        missing_rates.add(model_name)
        input_cost = 0.0
        output_cost = 0.0
    else:
        input_cost = (input_tokens / 1_000_000.0) * rate.input_per_1m_usd
        output_cost = (output_tokens / 1_000_000.0) * rate.output_per_1m_usd
    return {
        "job_id": job_id,
        "stage_name": stage_name,
        "usage_type": usage_type,
        "model": model_name,
        "input_tokens": input_tokens,
        "output_tokens": output_tokens,
        "input_cost_usd": round(input_cost, 8),
        "output_cost_usd": round(output_cost, 8),
        "total_cost_usd": round(input_cost + output_cost, 8),
    }


def _append_cost_sheet(path: Path, record: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fieldnames = [
        "timestamp_utc",
        "job_id",
        "cost_per_run_usd",
        "cost_status",
        "missing_model_rates",
        "pricing_source_url",
    ]
    exists = path.exists()
    with path.open("a", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fieldnames)
        if not exists:
            writer.writeheader()
        writer.writerow(
            {
                "timestamp_utc": record["timestamp_utc"],
                "job_id": record["job_id"],
                "cost_per_run_usd": record["cost_per_run_usd"],
                "cost_status": record["cost_status"],
                "missing_model_rates": ",".join(record["missing_model_rates"]),
                "pricing_source_url": record["pricing_source_url"],
            }
        )


def _write_breakdown_sheet(path: Path, line_items: list[dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=_breakdown_fieldnames(include_timestamp=False))
        writer.writeheader()
        for item in line_items:
            writer.writerow(_breakdown_row(item))


def _append_breakdown_sheet(path: Path, timestamp_utc: str, line_items: list[dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    exists = path.exists()
    with path.open("a", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=_breakdown_fieldnames(include_timestamp=True))
        if not exists:
            writer.writeheader()
        for item in line_items:
            row = {"timestamp_utc": timestamp_utc}
            row.update(_breakdown_row(item))
            writer.writerow(row)


def _breakdown_fieldnames(include_timestamp: bool) -> list[str]:
    fields = [
        "job_id",
        "stage_name",
        "usage_type",
        "model",
        "input_tokens",
        "output_tokens",
        "input_cost_usd",
        "output_cost_usd",
        "total_cost_usd",
    ]
    if include_timestamp:
        return ["timestamp_utc", *fields]
    return fields


def _breakdown_row(item: dict[str, Any]) -> dict[str, Any]:
    return {
        "job_id": item["job_id"],
        "stage_name": item["stage_name"],
        "usage_type": item["usage_type"],
        "model": item["model"],
        "input_tokens": item["input_tokens"],
        "output_tokens": item["output_tokens"],
        "input_cost_usd": item["input_cost_usd"],
        "output_cost_usd": item["output_cost_usd"],
        "total_cost_usd": item["total_cost_usd"],
    }
