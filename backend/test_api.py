"""Offline API contract tests. No model downloads or provider calls."""

import os
import unittest
from unittest.mock import Mock, patch

from fastapi.testclient import TestClient

from app import jd_matcher, knowledge, main


class ApiTests(unittest.TestCase):
    def setUp(self):
        self.client = TestClient(main.app)
        self.addCleanup(self.client.close)
        main.get_client.cache_clear()
        self.addCleanup(main.get_client.cache_clear)
        budget = patch.object(main, "_requests", main.RequestWindow())
        budget.start()
        self.addCleanup(budget.stop)

    def test_health_and_greeting_without_credentials(self):
        with patch.dict(os.environ, {"GROQ_API_KEY": ""}):
            self.assertEqual(self.client.get("/api/health").status_code, 200)
            reply = self.client.post("/api/chat", json={"message": "Hello!"})
            self.assertEqual(reply.status_code, 200)
            self.assertEqual(reply.json()["sources"], [])

    def test_blank_inputs_rejected(self):
        for route, field in [("chat", "message"), ("jd-match", "job_description")]:
            reply = self.client.post("/api/" + route, json={field: " " * 80})
            self.assertEqual(reply.status_code, 422)

    def test_embedding_cooldown(self):
        with patch.object(knowledge, "_retry_at", 0), patch.object(
            knowledge, "embed_texts", side_effect=RuntimeError
        ) as encode:
            for _ in range(2):
                matches = knowledge.retrieve("MemoryMesh")
                self.assertIn("MemoryMesh", matches[0]["title"])
            encode.assert_called_once()

    @patch.object(main, "retrieve", return_value=[{"title": "Study", "content": "Sample"}])
    def test_chat_contract(self, retrieve):
        with patch.object(main, "get_client") as client:
            choice = Mock()
            client.return_value.chat.completions.create.return_value.choices = [choice]
            choice.message.content = " Sample answer "
            reply = self.client.post("/api/chat", json={"message": "What study?"})
            self.assertEqual(reply.json(), {"answer": "Sample answer", "sources": ["Study"]})
            choice.message.content = "   "
            reply = self.client.post("/api/chat", json={"message": "What study?"})
            self.assertEqual(reply.status_code, 502)

    def test_shared_limit(self):
        for _ in range(20):
            self.client.post("/api/chat", json={"message": "hey"})
        response = self.client.post("/api/jd-match", json={"job_description": "Python " * 12})
        self.assertEqual(response.status_code, 429)

    def test_invalid_match_rows(self):
        invalid = {"technical_matches": [], "education_matches": [None], "experience_matches": []}
        with patch.object(jd_matcher, "_call_llm", return_value=invalid):
            with self.assertRaises(ValueError):
                jd_matcher.compare_resume({"technical_skills": []}, Mock(), "test")

    def test_invalid_jd_output(self):
        with patch.object(main, "get_client"), patch.object(
            main, "analyze_job_description", side_effect=ValueError("private input")
        ):
            reply = self.client.post("/api/jd-match", json={"job_description": "Python " * 12})
            self.assertEqual(reply.status_code, 502)
            self.assertNotIn("private input", reply.text)

    def test_empty_requirements_cannot_receive_a_score(self):
        with patch.object(jd_matcher, "_call_llm", return_value={}):
            with self.assertRaisesRegex(ValueError, "No technical requirements"):
                jd_matcher.extract_requirements("Python " * 12, Mock(), "test")
