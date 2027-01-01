import asyncio
import os
import tempfile
import time
import unittest
from unittest.mock import patch

os.environ.setdefault("DJJ_DATA", tempfile.mkdtemp(prefix="djj-budget-test-"))

from api import server


class RandomBudgetTests(unittest.TestCase):
    def test_group_stops_at_deadline_without_penalizing_source(self):
        calls = []
        failed = []

        async def slow(name, meta):
            calls.append(name)
            await asyncio.sleep(5)

        def pick(group, exclude=None):
            return "next-source" if len(calls) == 0 else None

        async def run():
            deadline = time.monotonic() + 0.15
            with patch.object(server, "_fetch_one_source", slow), \
                 patch.object(server, "pick_source_from_group", pick), \
                 patch.object(server, "get_remote_meta", lambda name: {"url": "http://example.invalid"}), \
                 patch.object(server, "report_source_fail", lambda *a: failed.append(a)):
                t0 = time.monotonic()
                result = await server._fetch_group("网络", deadline=deadline)
                elapsed = time.monotonic() - t0
            return result, elapsed

        result, elapsed = asyncio.run(run())
        self.assertIsNone(result)
        self.assertLess(elapsed, 1.5)
        self.assertEqual(len(calls), 1)
        self.assertEqual(failed, [])

    def test_api_random_passes_shared_deadline_to_group(self):
        seen = {}

        async def fake_group(group, max_attempts=None, deadline=None):
            seen["deadline"] = deadline
            return None

        async def run():
            with patch.object(server, "get_random_any", lambda: None), \
                 patch.object(server, "get_source_list", lambda: ["网络"]), \
                 patch.object(server, "is_group_source", lambda s: s == "网络"), \
                 patch.object(server, "is_remote_source", lambda s: False), \
                 patch.object(server, "random") as fake_random, \
                 patch.object(server, "_fetch_group", fake_group):
                fake_random.choice = lambda seq: seq[0]
                t0 = time.monotonic()
                resp = await server.api_random()
                return resp, time.monotonic() - t0

        resp, elapsed = asyncio.run(run())
        self.assertEqual(resp.status_code, 404)
        self.assertIn("deadline", seen)
        self.assertGreater(seen["deadline"] - time.monotonic(), 0)
        self.assertLess(elapsed, 1.0)


if __name__ == "__main__":
    unittest.main()
