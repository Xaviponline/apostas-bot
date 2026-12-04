"""Exercise real ASGI middleware, not just endpoint functions."""
import os
import tempfile
import unittest
from unittest.mock import patch

class HealthHTTPTests(unittest.TestCase):
    def test_health_and_auth_via_asgi(self):
        from fastapi.testclient import TestClient
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, {
            "LAB_LOCAL_DIR":folder,"LAB_INGEST_TOKEN":"unit-test-token",
        }):
            from research_lab.api import app
            with TestClient(app) as client:
                response=client.get("/health")
                self.assertEqual(response.status_code,200)
                self.assertTrue(response.json()["ok"])
                self.assertIn(client.get("/status").status_code,(401,503))
                self.assertIn(client.post("/ingest",json={}).status_code,(401,503))
