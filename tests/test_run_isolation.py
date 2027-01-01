import importlib.util
import unittest
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from types import SimpleNamespace
from unittest.mock import patch

from thermolit import graph


class TestRunIsolation(unittest.TestCase):
    def test_interleaved_pipeline_nodes_have_separate_usage(self):
        barrier = Barrier(2, timeout=10)

        class FakeLLM:
            def __init__(self, **kwargs):
                pass

            def invoke(self, messages, **kwargs):
                count = int(messages[0].content)
                return SimpleNamespace(content="ok", usage_metadata={
                    "input_tokens": count, "output_tokens": count * 2})

        def node(state):
            barrier.wait()
            llm = graph._make_llm()
            llm.invoke([SimpleNamespace(content=state["initial_query"])])
            return {"material_system": state["initial_query"]}

        app = graph.SurveyPipeline([("one", node)])
        with patch.object(graph, "build_survey_app", return_value=app), \
             patch.object(graph, "OpenAICompatibleClient", FakeLLM), \
             patch.object(graph, "get_global_cache", return_value=None):
            with ThreadPoolExecutor(max_workers=2) as pool:
                a = pool.submit(graph.run_agent, "3", check_dois=False)
                b = pool.submit(graph.run_agent, "7", check_dois=False)
                first, second = a.result(), b.result()
        self.assertEqual(first["metrics"]["llm_usage"]["input_tokens"], 3)
        self.assertEqual(second["metrics"]["llm_usage"]["input_tokens"], 7)
        self.assertEqual(first["metrics"]["llm_usage"]["requests"], 1)
        self.assertEqual(second["metrics"]["llm_usage"]["requests"], 1)
        self.assertEqual(first["material_system"], "3")
        self.assertEqual(second["material_system"], "7")


@unittest.skipIf(importlib.util.find_spec("fastapi") is None, "fastapi extra not installed")
class TestApiConstraints(unittest.TestCase):
    def test_profile_and_bounds(self):
        from pydantic import ValidationError

        from thermolit.api import SurveyRequest
        self.assertEqual(SurveyRequest(query="test", followup=0).followup, 0)
        for kwargs in ({"profile": "unknown"}, {"top_k": 0}, {"followup": 9}):
            with self.assertRaises(ValidationError):
                SurveyRequest(query="test", **kwargs)


class TestRunAgentConstraints(unittest.TestCase):
    def test_run_agent_rejects_invalid_options_before_building_graph(self):
        for kwargs in (
            {"top_k": 0}, {"top_k": 21}, {"top_k": True}, {"top_k": "3"},
            {"num_followup": -1}, {"num_followup": 9},
            {"num_followup": False}, {"num_followup": "0"},
        ):
            with self.subTest(kwargs=kwargs), patch.object(graph, "build_survey_app") as build:
                with self.assertRaises(ValueError):
                    graph.run_agent("test", check_dois=False, **kwargs)
                build.assert_not_called()

    def test_zero_followup_is_preserved_as_an_explicit_option(self):
        captured = {}

        class App:
            def invoke(self, state):
                captured.update(state)
                return {"metrics": {}, "all_records": [], "hypotheses": []}

        with patch.object(graph, "build_survey_app", return_value=App()), \
             patch.object(graph.doi_mod, "extract_dois", return_value=[]):
            graph.run_agent("test", top_k=1, num_followup=0, check_dois=False)

        self.assertEqual(captured["search_top_k"], 1)
        self.assertEqual(captured["num_followup"], 0)


@unittest.skipIf(importlib.util.find_spec("fastapi") is None, "fastapi extra not installed")
class TestApiCapacityAndRetention(unittest.TestCase):
    def test_queue_capacity_and_release_after_failed_job(self):
        import threading
        from unittest.mock import MagicMock

        from fastapi import HTTPException

        from thermolit import api
        pending = []
        executor = MagicMock()
        executor.submit.side_effect = lambda fn, *args: pending.append((fn, args))
        with patch.object(api, "_jobs", {}), patch.object(api, "_executor", executor), \
             patch.object(api, "_capacity", threading.BoundedSemaphore(10)), \
             patch("thermolit.graph.run_agent", side_effect=RuntimeError("failed")):
            req = api.SurveyRequest(query="test")
            jobs = [api.submit_survey(req) for _ in range(10)]
            with self.assertRaises(HTTPException) as caught:
                api.submit_survey(req)
            self.assertEqual(caught.exception.status_code, 429)
            fn, args = pending.pop(0)
            fn(*args)
            self.assertEqual(api.job_status(jobs[0]["job_id"])["status"], "error")
            self.assertEqual(api.submit_survey(req)["status"], "queued")

    def test_pruning_preserves_active_and_hides_timestamp(self):
        from fastapi import HTTPException

        from thermolit import api
        jobs = {
            "expired": {"status": "done", "_completed_at": 1.0},
            "recent": {"status": "done", "_completed_at": 100.0},
            "active": {"status": "running"},
        }
        with patch.object(api, "_jobs", jobs), patch.object(api, "_completed_ttl_seconds", 50), \
             patch("thermolit.api.time.monotonic", return_value=110.0):
            with self.assertRaises(HTTPException):
                api.job_status("expired")
            self.assertEqual(api.job_status("active")["status"], "running")
            self.assertNotIn("_completed_at", api.job_status("recent"))

    def test_shutdown_drains_jobs_and_rejects_new_submissions(self):
        import asyncio
        import threading
        from concurrent.futures import ThreadPoolExecutor

        from fastapi import HTTPException

        from thermolit import api
        release = threading.Event()
        started = threading.Event()

        def blocked(*args, **kwargs):
            started.set()
            release.wait(5)
            return {"metrics": {}}

        async def exercise():
            async with api._lifespan(api.app):
                result = api.submit_survey(api.SurveyRequest(query="test"))
                self.assertTrue(await asyncio.to_thread(started.wait, 2))

                async def release_later():
                    await asyncio.sleep(0.1)
                    release.set()

                releaser = asyncio.create_task(release_later())
            await releaser
            self.assertEqual(api.job_status(result["job_id"])["status"], "done")
            with self.assertRaises(HTTPException) as caught:
                api.submit_survey(api.SurveyRequest(query="test"))
            self.assertEqual(caught.exception.status_code, 503)

        with patch.object(api, "_jobs", {}), \
             patch.object(api, "_executor", ThreadPoolExecutor(max_workers=1)), \
             patch.object(api, "_capacity", threading.BoundedSemaphore(10)), \
             patch.object(api, "_accepting", True), \
             patch("thermolit.graph.run_agent", side_effect=blocked):
            asyncio.run(exercise())
