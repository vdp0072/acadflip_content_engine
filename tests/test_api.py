from __future__ import annotations

import json
import tempfile
import time
import unittest
import uuid
from pathlib import Path

from acadflip_content_api.schemas import AuthLoginRequest, TopicRequestModel
from acadflip_content_api.llm import DeterministicStructuredProvider, NoOpLLMStageValidator
from acadflip_content_api.server import create_app


class ApiTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.app = create_app(
            checkpoint_root=self.tmp.name,
            output_root=f"{self.tmp.name}/output",
            provider=DeterministicStructuredProvider(),
            llm_validator=NoOpLLMStageValidator(),
        )

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_app_exposes_expected_routes_and_can_queue_generation(self):
        route_paths = {route.path for route in self.app.routes}
        self.assertIn("/health", route_paths)
        self.assertIn("/auth/login", route_paths)
        self.assertIn("/jobs", route_paths)
        self.assertIn("/modules/generate", route_paths)
        self.assertIn("/jobs/{job_id}", route_paths)
        self.assertIn("/jobs/{job_id}/artifacts", route_paths)
        self.assertIn("/jobs/{job_id}/artifacts/{artifact_name}", route_paths)

        health_route = next(route for route in self.app.routes if route.path == "/health")
        health = health_route.endpoint()
        self.assertEqual(health.status, "ok")

        login_route = next(route for route in self.app.routes if route.path == "/auth/login")
        login = login_route.endpoint(AuthLoginRequest(username="admin", password="Pixa123"))
        self.assertEqual(login.username, "admin")
        self.assertTrue(login.token)

        generate_route = next(route for route in self.app.routes if route.path == "/modules/generate")
        payload = TopicRequestModel(
            topic="Second Law of Thermodynamics",
            subtopics=[
                "Kelvin-Planck Statement",
                "Clausius Statement",
                "Entropy",
                "Irreversibility",
                "Heat Engines",
            ],
            target_audience="2nd year Mechanical Engineering",
        )
        response = generate_route.endpoint(payload)
        self.assertEqual(response.status, "queued")
        self.assertTrue(response.job_id)

        registry = self.app.state.registry
        job = None
        for _ in range(50):
            job = registry.get(response.job_id)
            if job and job["state"] in {"completed", "failed"}:
                break
            time.sleep(0.02)

        self.assertIsNotNone(job)
        self.assertEqual(job["job_id"], response.job_id)
        self.assertIn(job["state"], {"queued", "running", "completed"})
        if job["state"] == "completed":
            self.assertEqual(job["result"]["deck"]["metadata"]["topic"], "Second Law of Thermodynamics")
            self.assertIn("metrics_summary", job["result"])
            self.assertEqual(job["result"]["metrics_summary"]["stage_count"], 5)
            self.assertEqual(
                [stage["stage_name"] for stage in job["result"]["metrics_summary"]["stages"]],
                ["learning_plan", "slides", "mcqs", "quiz", "package"],
            )

    def test_generate_reuses_completed_topic_audience_unless_forced(self):
        generate_route = next(route for route in self.app.routes if route.path == "/modules/generate")
        payload = TopicRequestModel(
            topic="Entropy",
            subtopics=["Entropy", "Irreversibility", "Heat Transfer", "State Functions"],
            target_audience="2nd year Mechanical Engineering",
        )
        first = generate_route.endpoint(payload)
        job = None
        for _ in range(100):
            job = self.app.state.registry.get(first.job_id)
            if job and job["state"] == "completed":
                break
            time.sleep(0.02)
        self.assertIsNotNone(job)
        self.assertEqual(job["state"], "completed")

        reused = generate_route.endpoint(
            TopicRequestModel(
                topic=" entropy ",
                subtopics=["Different emphasis"],
                target_audience="2ND   year mechanical engineering",
            )
        )
        self.assertEqual(reused.job_id, first.job_id)
        self.assertEqual(reused.status, "completed")
        self.assertTrue(reused.reused)
        self.assertEqual(reused.request_key, "entropy::2nd year mechanical engineering")

        forced = generate_route.endpoint(
            TopicRequestModel(
                topic="Entropy",
                subtopics=["Different emphasis"],
                target_audience="2nd year Mechanical Engineering",
                force_regenerate=True,
            )
        )
        self.assertNotEqual(forced.job_id, first.job_id)
        self.assertFalse(forced.reused)
        for _ in range(100):
            forced_job = self.app.state.registry.get(forced.job_id)
            if forced_job and forced_job["state"] in {"completed", "failed"}:
                break
            time.sleep(0.02)

    def test_artifact_manifest_and_download_routes(self):
        generate_route = next(route for route in self.app.routes if route.path == "/modules/generate")
        artifacts_route = next(route for route in self.app.routes if route.path == "/jobs/{job_id}/artifacts")
        artifact_download_route = next(
            route for route in self.app.routes if route.path == "/jobs/{job_id}/artifacts/{artifact_name}"
        )

        payload = TopicRequestModel(
            topic="Entropy",
            subtopics=["Entropy", "Irreversibility", "Heat Transfer", "State Functions"],
            target_audience="2nd year Mechanical Engineering",
        )
        response = generate_route.endpoint(payload)
        job = None
        for _ in range(100):
            job = self.app.state.registry.get(response.job_id)
            if job and job["state"] == "completed":
                break
            time.sleep(0.02)

        self.assertIsNotNone(job)

        artifacts = artifacts_route.endpoint(response.job_id)
        self.assertEqual(artifacts.job_id, response.job_id)
        self.assertGreater(len(artifacts.artifacts), 0)
        artifact_names = {item.name for item in artifacts.artifacts}
        self.assertIn("deck.json", artifact_names)
        self.assertIn("cost_per_run.json", artifact_names)
        self.assertIn("cost_breakdown.csv", artifact_names)
        self.assertIsNotNone(artifacts.cost_per_run_usd)
        self.assertEqual(artifacts.cost_status, "complete")

        download = artifact_download_route.endpoint(response.job_id, "deck.json")
        self.assertEqual(download.filename, "deck.json")

    def test_job_status_and_listing_expose_operational_fields(self):
        generate_route = next(route for route in self.app.routes if route.path == "/modules/generate")
        status_route = next(route for route in self.app.routes if route.path == "/jobs/{job_id}")
        list_route = next(route for route in self.app.routes if route.path == "/jobs")

        payload = TopicRequestModel(
            topic="Second Law of Thermodynamics",
            subtopics=[
                "Kelvin-Planck Statement",
                "Clausius Statement",
                "Entropy",
                "Irreversibility",
                "Heat Engines",
            ],
            target_audience="2nd year Mechanical Engineering",
        )
        response = generate_route.endpoint(payload)
        job = None
        for _ in range(100):
            job = self.app.state.registry.get(response.job_id)
            if job and job["state"] == "completed":
                break
            time.sleep(0.02)

        self.assertIsNotNone(job)

        status = status_route.endpoint(response.job_id)
        self.assertEqual(status.job_id, response.job_id)
        self.assertEqual(status.state, "completed")
        self.assertEqual(status.current_stage, "package")
        self.assertEqual(status.completed_stages, ["learning_plan", "slides", "mcqs", "quiz", "package"])
        self.assertIsNotNone(status.metrics_summary)
        self.assertEqual(status.metrics_summary["stage_count"], 5)

        listing = list_route.endpoint()
        self.assertGreaterEqual(len(listing.jobs), 1)
        matching_job = next(item for item in listing.jobs if item.job_id == response.job_id)
        self.assertEqual(matching_job.state, "completed")
        self.assertEqual(matching_job.current_stage, "package")
        self.assertEqual(matching_job.completed_stages, ["learning_plan", "slides", "mcqs", "quiz", "package"])
        self.assertIsNotNone(matching_job.metrics_summary)
        self.assertEqual(matching_job.metrics_summary["stage_count"], 5)

    def test_completed_job_persists_across_app_restart(self):
        payload = TopicRequestModel(
            topic="Second Law of Thermodynamics",
            subtopics=[
                "Kelvin-Planck Statement",
                "Clausius Statement",
                "Entropy",
                "Irreversibility",
                "Heat Engines",
            ],
            target_audience="2nd year Mechanical Engineering",
        )
        first_app = create_app(
            checkpoint_root=self.tmp.name,
            output_root=f"{self.tmp.name}/output",
            provider=DeterministicStructuredProvider(),
            llm_validator=NoOpLLMStageValidator(),
        )
        generate_route = next(route for route in first_app.routes if route.path == "/modules/generate")
        response = generate_route.endpoint(payload)
        job_id = response.job_id

        first_registry = first_app.state.registry
        job = None
        for _ in range(100):
            job = first_registry.get(job_id)
            if job and job["state"] == "completed":
                break
            time.sleep(0.02)

        self.assertIsNotNone(job)
        self.assertEqual(job["state"], "completed")

        second_app = create_app(
            checkpoint_root=self.tmp.name,
            output_root=f"{self.tmp.name}/output",
            provider=DeterministicStructuredProvider(),
            llm_validator=NoOpLLMStageValidator(),
        )
        second_registry = second_app.state.registry
        restored = second_registry.get(job_id)
        self.assertIsNotNone(restored)
        self.assertEqual(restored["state"], "completed")
        self.assertEqual(restored["job_id"], job_id)
        self.assertEqual(restored["result"]["deck"]["metadata"]["topic"], "Second Law of Thermodynamics")

    def test_queued_job_recovers_on_app_start(self):
        job_id = str(uuid.uuid4())
        request_payload = {
            "topic": "Entropy",
            "subtopics": ["Entropy", "Irreversibility", "Heat Transfer", "State Functions"],
            "target_audience": "2nd year Mechanical Engineering",
        }
        job_dir = Path(self.tmp.name) / "jobs"
        job_dir.mkdir(parents=True, exist_ok=True)
        (job_dir / f"{job_id}.json").write_text(
            json.dumps(
                {
                    "job_id": job_id,
                    "state": "queued",
                    "request": request_payload,
                },
                sort_keys=True,
                separators=(",", ":"),
                ensure_ascii=True,
            ),
            encoding="utf-8",
        )

        app = create_app(
            checkpoint_root=self.tmp.name,
            output_root=f"{self.tmp.name}/output",
            provider=DeterministicStructuredProvider(),
            llm_validator=NoOpLLMStageValidator(),
        )
        registry = app.state.registry
        job = None
        for _ in range(100):
            job = registry.get(job_id)
            if job and job["state"] == "completed":
                break
            time.sleep(0.02)

        self.assertIsNotNone(job)
        self.assertEqual(job["state"], "completed")
        self.assertEqual(job["result"]["deck"]["metadata"]["topic"], "Entropy")
        self.assertIn("metrics_summary", job["result"])
        self.assertEqual(job["result"]["metrics_summary"]["stage_count"], 5)

    def test_failed_job_persists_across_app_restart(self):
        class FailingProvider(DeterministicStructuredProvider):
            def generate(self, stage_name, request, context, model_name, validator_feedback=None):
                if stage_name == "learning_plan":
                    raise RuntimeError("learning plan unavailable")
                return super().generate(stage_name, request, context, model_name, validator_feedback)

        first_app = create_app(
            checkpoint_root=self.tmp.name,
            output_root=f"{self.tmp.name}/output",
            provider=FailingProvider(),
            llm_validator=NoOpLLMStageValidator(),
        )
        generate_route = next(route for route in first_app.routes if route.path == "/modules/generate")
        payload = TopicRequestModel(
            topic="Entropy",
            subtopics=["Entropy", "Irreversibility", "Heat Transfer", "State Functions"],
            target_audience="2nd year Mechanical Engineering",
        )
        response = generate_route.endpoint(payload)
        job_id = response.job_id

        first_registry = first_app.state.registry
        job = None
        for _ in range(100):
            job = first_registry.get(job_id)
            if job and job["state"] == "failed":
                break
            time.sleep(0.02)

        self.assertIsNotNone(job)
        self.assertEqual(job["state"], "failed")
        self.assertIn("learning plan unavailable", job["error"])

        second_app = create_app(
            checkpoint_root=self.tmp.name,
            output_root=f"{self.tmp.name}/output",
            provider=FailingProvider(),
            llm_validator=NoOpLLMStageValidator(),
        )
        restored = second_app.state.registry.get(job_id)
        self.assertIsNotNone(restored)
        self.assertEqual(restored["state"], "failed")
        self.assertEqual(restored["job_id"], job_id)
        self.assertIn("learning plan unavailable", restored["error"])

        status_route = next(route for route in self.app.routes if route.path == "/jobs/{job_id}")
        status = status_route.endpoint(job_id)
        self.assertEqual(status.state, "failed")
        self.assertEqual(status.error, "learning plan unavailable")
        self.assertIsNone(status.metrics_summary)


if __name__ == "__main__":
    unittest.main()
