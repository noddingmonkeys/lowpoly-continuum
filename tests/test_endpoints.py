import json
import tempfile
import unittest
from pathlib import Path

from app import endpoints
from app.config import DEFAULTS, Settings


class FakeUsage:
    def __init__(self, hours):
        self.hours = hours

    def endpoint_summary(self, endpoint_id):
        if endpoint_id not in self.hours:
            return {}
        return {"week_hours": self.hours[endpoint_id]}

    def week_start(self):
        return "2026-12-14"


class EndpointTests(unittest.TestCase):
    def make_settings(self, tmp):
        return Settings(raw=json.loads(json.dumps(DEFAULTS)), root=Path(tmp))

    def test_default_migrates_legacy_url(self):
        with tempfile.TemporaryDirectory() as tmp:
            settings = self.make_settings(tmp)
            rows = endpoints.normalized(settings)
            self.assertEqual(len(rows), 1)
            self.assertEqual(rows[0]["id"], "local")
            self.assertEqual(rows[0]["url"], "http://127.0.0.1:8188")

    def test_add_activate_and_failover_order(self):
        with tempfile.TemporaryDirectory() as tmp:
            settings = self.make_settings(tmp)
            endpoints.upsert(
                settings,
                {
                    "label": "Kaggle T4",
                    "url": "https://one.trycloudflare.com",
                    "weekly_hours": 30,
                },
            )
            endpoints.upsert(
                settings,
                {
                    "label": "Colab T4",
                    "url": "https://two.trycloudflare.com",
                    "weekly_hours": 12,
                },
            )
            self.assertEqual(len(endpoints.normalized(settings)), 3)
            endpoints.set_active(settings, "kaggle-t4")
            ordered = endpoints.candidates(settings)
            self.assertEqual(ordered[0]["id"], "kaggle-t4")
            self.assertEqual(endpoints.active_id(settings), "kaggle-t4")

    def test_auto_prefers_remaining_budget_and_skips_exhausted(self):
        with tempfile.TemporaryDirectory() as tmp:
            settings = self.make_settings(tmp)
            endpoints.upsert(settings, {"label": "A", "url": "https://a.example", "weekly_hours": 10})
            endpoints.upsert(settings, {"label": "B", "url": "https://b.example", "weekly_hours": 30})
            ordered = endpoints.candidates(settings, FakeUsage({"a": 1, "b": 2}))
            self.assertEqual(ordered[0]["id"], "b")
            exhausted = endpoints.candidates(settings, FakeUsage({"a": 10, "b": 30}))
            self.assertEqual([row["id"] for row in exhausted], ["local"])
            blocked = endpoints.candidates(settings, FakeUsage({"a": 10, "b": 30, "local": 0}))
            self.assertEqual(len(blocked), 1)

    def test_remove_active_resets_to_auto(self):
        with tempfile.TemporaryDirectory() as tmp:
            settings = self.make_settings(tmp)
            endpoint = endpoints.upsert(settings, {"label": "Temp", "url": "https://temp.example"})
            endpoints.set_active(settings, endpoint["id"])
            endpoints.remove(settings, endpoint["id"])
            self.assertEqual(endpoints.active_id(settings), "auto")
            self.assertEqual(len(endpoints.normalized(settings)), 1)


if __name__ == "__main__":
    unittest.main()
