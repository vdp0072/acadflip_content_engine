from __future__ import annotations

import json
import unittest
from unittest.mock import patch

from acadflip_content_api.llm import OpenAIProviderConfig, OpenAIResponsesStructuredProvider
from acadflip_content_api.model_config import STAGE_MODELS
from acadflip_content_api.models import TopicRequest
from acadflip_content_api.prompts import SOURCE_MATERIAL_INSTRUCTIONS, build_stage_prompt_request


class OpenAIProviderTests(unittest.TestCase):
    def test_generate_builds_structured_request_and_parses_response(self) -> None:
        provider = OpenAIResponsesStructuredProvider(
            OpenAIProviderConfig(
                api_key="sk-test",
                base_url="https://api.openai.com",
                cost_per_1k_tokens=0.5,
            )
        )
        request_payload = TopicRequest(
            topic="Entropy",
            subtopics=["Entropy", "Irreversibility", "Heat Transfer", "State Functions"],
            target_audience="2nd year Mechanical Engineering",
            lecture_notes="Entropy increases in isolated systems.",
            reference_material="Second law reference sheet: entropy and irreversibility.",
        )
        response_body = {
            "output": [
                {
                    "type": "message",
                    "content": [
                        {
                            "type": "output_text",
                            "text": json.dumps(
                                {
                                    "learning_objectives": [
                                        {
                                            "id": "LO1",
                                            "text": "Explain entropy",
                                            "taxonomy_level": "understand",
                                        },
                                        {
                                            "id": "LO2",
                                            "text": "Apply entropy",
                                            "taxonomy_level": "apply",
                                        },
                                        {
                                            "id": "LO3",
                                            "text": "Analyze irreversibility",
                                            "taxonomy_level": "analyze",
                                        },
                                        {
                                            "id": "LO4",
                                            "text": "Evaluate state functions",
                                            "taxonomy_level": "evaluate",
                                        },
                                    ],
                                    "lesson_plan": [
                                        {
                                            "section": "Introduction",
                                            "linked_los": ["LO1"],
                                            "duration_min": 10,
                                        },
                                        {
                                            "section": "Core concept 2",
                                            "linked_los": ["LO2"],
                                            "duration_min": 10,
                                        },
                                        {
                                            "section": "Core concept 3",
                                            "linked_los": ["LO3"],
                                            "duration_min": 10,
                                        },
                                        {
                                            "section": "Recap",
                                            "linked_los": ["LO4"],
                                            "duration_min": 15,
                                        },
                                    ],
                                }
                            ),
                        }
                    ],
                }
            ],
            "usage": {"input_tokens": 12, "output_tokens": 34},
        }
        captured: dict[str, object] = {}

        def fake_post(body):
            captured["body"] = body
            return response_body

        with patch.object(provider, "_post_json", side_effect=fake_post):
            generation = provider.generate(
                "learning_plan",
                request_payload,
                {
                    "source_material": {
                        "lecture_notes": "Entropy increases in isolated systems.",
                        "reference_material": "Second law reference sheet: entropy and irreversibility.",
                        "instructions": [
                            SOURCE_MATERIAL_INSTRUCTIONS[0],
                        ],
                    }
                },
                STAGE_MODELS["learning_plan"],
                validator_feedback=["tighten objective wording"],
            )

        self.assertEqual(generation.model_name, STAGE_MODELS["learning_plan"])
        self.assertEqual(generation.prompt_tokens, 12)
        self.assertEqual(generation.completion_tokens, 34)
        self.assertEqual(generation.payload["learning_objectives"][0]["id"], "LO1")
        self.assertEqual(captured["body"]["model"], STAGE_MODELS["learning_plan"])
        self.assertEqual(captured["body"]["text"]["format"]["type"], "json_schema")
        self.assertTrue(captured["body"]["text"]["format"]["strict"])
        self.assertEqual(captured["body"]["max_output_tokens"], 1500)
        prompt_text = captured["body"]["input"][0]["content"][0]["text"]
        user_text = captured["body"]["input"][1]["content"][0]["text"]
        self.assertIn("source material", prompt_text.lower())
        self.assertIn("Entropy increases in isolated systems.", prompt_text)
        self.assertIn("Second law reference sheet: entropy and irreversibility.", prompt_text)
        self.assertNotIn("Entropy increases in isolated systems.", user_text)
        self.assertNotIn("Second law reference sheet: entropy and irreversibility.", user_text)
        self.assertNotIn("source_material", user_text)

    def test_slide_prompt_uses_compact_bounded_contract(self) -> None:
        request_payload = TopicRequest(
            topic="Matrices",
            subtopics=["Matrix addition", "Matrix multiplication", "Determinants", "Inverse matrices"],
            target_audience="First year engineering students",
        )
        prompt = build_stage_prompt_request(
            "slides",
            request_payload,
            {
                "learning_objectives": [
                    {"id": "LO1", "text": "Explain matrix addition", "taxonomy_level": "understand"},
                ],
                "lesson_plan": [
                    {"section": "Matrix addition", "linked_los": ["LO1"], "duration_min": 10},
                ],
                "lo_ids": ["LO1"],
            },
            validator_feedback=None,
        )

        self.assertEqual(prompt.max_output_tokens, 8000)
        self.assertIn("concise text-only slide deck", prompt.instructions)
        self.assertIn("self-paced learning", prompt.instructions)
        self.assertIn("Do not exceed 8 slides total", prompt.instructions)
        self.assertIn("at most one worked example or mini-example", prompt.instructions)
        self.assertIn("Do not include diagram hints", prompt.instructions)
        self.assertIn("compact_self_paced_learning_deck", prompt.user_text)
        self.assertIn("Use teaching_explanation, not only bullets", prompt.user_text)
        self.assertNotIn('"context"', prompt.user_text)


if __name__ == "__main__":
    unittest.main()
