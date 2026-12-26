from __future__ import annotations

import tempfile
import io
from urllib.error import HTTPError
import threading
import unittest
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock, Mock, patch

from spectarr_converter.models import ConversionResult, OutputArtifact
from spectarr_converter.service import ConversionService
from spectarr_converter.worker import (
    REPORT_FIELD_LIMIT,
    ApiConversionWorker,
    HttpWorkerApi,
    WorkerApiError,
    bounded_report,
)


class FakeConverter:
    def __init__(self, output: Path) -> None:
        self.output = output

    def convert_with_control(self, conversion_request, cancel_event=None, progress=None):
        if progress:
            progress("finished", 1.0)
        return ConversionResult(
            job_id=conversion_request.job_id,
            status="succeeded",
            recipe=conversion_request.recipe,
            image="rawbridge@sha256:1",
            started_at="start",
            finished_at="finish",
            duration_seconds=1.0,
            converter_version="1.2.0",
            command=["rawbridge", "convert"],
            outputs=[OutputArtifact(str(self.output), "mzML", self.output.stat().st_size, "a" * 64)],
            scratch_path=str(self.output.parent),
        )


class FakeApi:
    def __init__(self, source: Path) -> None:
        self.source = source
        self.patches: list[dict[str, Any]] = []
        self.current_state = "running"
        self.job_query = None

    def get(self, path: str, query=None):
        if path == "/api/v1/jobs":
            self.job_query = query
            return [{"id": "job-1", "kind": "convert"}]
        if path == "/api/v1/jobs/job-1":
            return {"id": "job-1", "state": self.current_state}
        if path.endswith("/location"):
            return {
                "path": str(self.source),
                "relative_path": "objects/sha256/aa/source",
                "filename": "source.raw",
            }
        if path.startswith("/api/v1/artifacts/"):
            return {"id": "artifact-1", "run_id": "run-1"}
        if path.startswith("/api/v1/recipes/"):
            return {
                "id": "recipe-1",
                "name": "archival-mzml-v1",
                "converter": "rawbridge",
                "converter_version": None,
                "output_format": "mzML",
                "parameters": {},
            }
        raise AssertionError(path)

    def post(self, path: str, payload=None):
        self.assert_path = path
        return {
            "id": "job-1",
            "kind": "convert",
            "input_artifact_id": "artifact-1",
            "recipe_id": "recipe-1",
            "attempts": 1,
            "parameters": {"recipe_fingerprint": "f" * 64},
        }

    def patch(self, path: str, payload: dict[str, Any]):
        self.patches.append(payload)
        return payload

    def upload_artifact(self, path: str, file_path: Path, fields: dict[str, str]):
        self.upload = (path, file_path, fields)
        return {"id": "output-1"}


class WorkerTests(unittest.TestCase):
    def test_claims_converts_uploads_and_completes_job(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            source = root / "source.raw"
            source.write_bytes(b"raw")
            scratch = root / "job"
            scratch.mkdir()
            output = scratch / "source.mzML"
            output.write_text("<mzML></mzML>")
            api = FakeApi(source)
            worker = ApiConversionWorker(api, FakeConverter(output))
            self.assertTrue(worker.process_one())
            self.assertEqual(api.job_query, {"claimable": "true", "kind": "convert", "limit": 20})
            self.assertEqual(api.upload[0], "/api/v1/runs/run-1/artifacts/upload")
            self.assertEqual(api.upload[2]["parent_artifact_id"], "artifact-1")
            self.assertEqual(api.upload[2]["expected_sha256"], "a" * 64)
            self.assertEqual(api.patches[-1]["state"], "succeeded")
            self.assertEqual(api.patches[-1]["output_artifact_id"], "output-1")
            metadata = __import__("json").loads(api.upload[2]["metadata_json"])
            self.assertEqual(metadata["converter_library_version"], "1.2.0")
            self.assertEqual(metadata["converter_command"], ["rawbridge", "convert"])
            self.assertEqual(metadata["container_format"], "plain")

    def test_bounds_the_conversion_report_to_the_upload_field_limit(self) -> None:
        report = {"schema": "s/1", "conversion": {"status": "ok", "warnings": ["w" * 100] * 10_000}}
        self.assertEqual(
            bounded_report(report),
            {"schema": "s/1", "conversion": {"status": "ok", "warnings": None}, "truncated": True},
        )
        small = {"schema": "s/1", "conversion": {"warnings": ["w"]}}
        self.assertIs(bounded_report(small), small)
        many = {"schema": "s/1", **{f"key{index}": "x" * 1000 for index in range(1000)}}
        self.assertLess(len(__import__("json").dumps(bounded_report(many))), REPORT_FIELD_LIMIT)

    def test_failed_conversion_marks_job_failed(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            source = root / "source.raw"
            source.write_bytes(b"raw")
            api = FakeApi(source)
            original_get = api.get

            def get(path: str, query=None):
                if path.startswith("/api/v1/recipes/"):
                    return {"id": "recipe-1", "name": "custom", "converter": "shell", "output_format": "mzML"}
                return original_get(path, query)

            api.get = get
            converter = ConversionService(root / "scratch", (root,), runner=Mock())
            ApiConversionWorker(api, converter).process_one()
            self.assertEqual(api.patches[-1]["state"], "failed")
            self.assertIn("Unsupported converter 'shell'", api.patches[-1]["error"])
            converter.runner.run.assert_not_called()

    def test_stops_without_failing_a_job_that_was_cancelled_and_retried(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            source = root / "source.raw"
            source.write_bytes(b"raw")
            api = FakeApi(source)
            api.current_state = "queued"
            claimed = api.post("/api/v1/jobs/job-1/claim")
            api.upload_artifact = Mock()
            stopped_early = []

            def post(path: str, payload=None):
                if path.endswith("/heartbeat"):
                    raise WorkerApiError(409, "Job is not leased to this worker")
                return claimed

            def update(path: str, payload: dict[str, Any]):
                if "state" in payload:
                    raise WorkerApiError(409, "Job is not leased to this worker")

            def convert(conversion_request, cancel_event=None, progress=None):
                stopped_early.append(cancel_event.wait(10))
                return Mock(status="cancelled", outputs=[], error="Conversion was cancelled", scratch_path=None)

            api.post = post
            api.patch = update
            self.assertTrue(
                ApiConversionWorker(api, Mock(convert_with_control=convert), heartbeat_seconds=1).process_one()
            )
            self.assertEqual(stopped_early, [True])
            api.upload_artifact.assert_not_called()

    def test_conversion_survives_a_failed_heartbeat(self) -> None:
        api = Mock()
        beats = threading.Event()
        attempts = []

        def post(path: str, payload=None):
            attempts.append(path)
            if len(attempts) == 1:
                raise WorkerApiError(500, "Internal Server Error")
            beats.set()

        def convert(conversion_request, cancel_event=None, progress=None):
            self.assertTrue(beats.wait(10))
            self.assertFalse(cancel_event.is_set())
            return "converted"

        api.get.return_value = {"state": "running"}
        api.post = post
        worker = ApiConversionWorker(api, Mock(convert_with_control=convert), heartbeat_seconds=1)
        self.assertEqual(worker._convert_with_heartbeat("job-1", Mock()), "converted")

    def test_removes_scratch_when_a_progress_update_finds_the_lease_gone(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            source = root / "source.raw"
            source.write_bytes(b"raw")
            api = FakeApi(source)
            api.current_state = "queued"

            def update(path: str, payload: dict[str, Any]):
                if payload != {"progress": 0.1}:
                    raise WorkerApiError(409, "Job is not leased to this worker")

            def run(source, output_dir, recipe, source_name, cancel_event, progress):
                (output_dir / "partial.mzML").write_bytes(b"partial")
                progress("converting", 0.5)

            api.patch = update
            converter = ConversionService(root / "scratch", (root,), runner=Mock(run=run))
            self.assertTrue(ApiConversionWorker(api, converter).process_one())
            self.assertEqual(list((root / "scratch").iterdir()), [])

    def test_removes_scratch_after_a_failed_conversion_or_upload(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            source = root / "source.raw"
            source.write_bytes(b"raw")

            def fail(source, output_dir, recipe, source_name, cancel_event, progress):
                (output_dir / "partial.mzML").write_bytes(b"partial")
                raise ValueError("unreadable source")

            api = FakeApi(source)
            converter = ConversionService(root / "scratch", (root,), runner=Mock(run=fail))
            ApiConversionWorker(api, converter).process_one()
            self.assertIn("unreadable source", api.patches[-1]["error"])
            self.assertEqual(list((root / "scratch").iterdir()), [])

            output = root / "job" / "source.mzML"
            output.parent.mkdir()
            output.write_text("<mzML></mzML>")
            api.upload_artifact = Mock(side_effect=WorkerApiError(500, "upload refused"))
            ApiConversionWorker(api, FakeConverter(output)).process_one()
            self.assertIn("upload refused", api.patches[-1]["error"])
            self.assertFalse(output.parent.exists())

    def test_maps_api_location_to_host_storage_root(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            source = root / "objects" / "sha256" / "aa" / "source"
            source.parent.mkdir(parents=True)
            source.write_bytes(b"raw")
            output = root / "source.mzML"
            output.write_text("<mzML></mzML>")
            api = FakeApi(source)
            worker = ApiConversionWorker(api, FakeConverter(output), local_storage_root=root)
            location = {"path": "/data/storage/objects/sha256/aa/source", "relative_path": "objects/sha256/aa/source"}
            self.assertEqual(worker._resolve_worker_source(location), str(source))

    def test_rejects_storage_relative_path_escape(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            worker = ApiConversionWorker(
                FakeApi(Path(temporary)),
                FakeConverter(Path(temporary) / "missing"),
                local_storage_root=Path(temporary),
            )
            with self.assertRaisesRegex(ValueError, "escapes"):
                worker._resolve_worker_source({"path": "/tmp/escape", "relative_path": "../../escape"})

    def test_run_forever_retries_temporary_api_outage(self) -> None:
        worker = ApiConversionWorker(Mock(), Mock())
        worker.process_one = Mock(
            side_effect=[
                RuntimeError("Spectarr API is unavailable: connection refused"),
                KeyboardInterrupt(),
            ]
        )
        with patch("spectarr_converter.worker.time.sleep") as sleep:
            with self.assertRaises(KeyboardInterrupt):
                worker.run_forever(0.5)
        sleep.assert_called_once_with(1.0)

    def test_run_forever_survives_server_errors_and_dropped_connections(self) -> None:
        for failure in (WorkerApiError(500, "database is locked"), ConnectionResetError("reset"), TimeoutError("slow")):
            with self.subTest(failure=failure):
                worker = ApiConversionWorker(Mock(), Mock())
                worker.process_one = Mock(side_effect=[failure, KeyboardInterrupt()])
                with patch("spectarr_converter.worker.time.sleep"), self.assertRaises(KeyboardInterrupt):
                    worker.run_forever(0.5)

    def test_maintenance_response_preserves_worker_loop(self) -> None:
        api = HttpWorkerApi("http://spectarr.test")
        response = HTTPError("http://spectarr.test/api/v1/jobs", 503, "Maintenance", {}, io.BytesIO(b"Storage maintenance is in progress"))
        worker = ApiConversionWorker(api, Mock())
        with patch("spectarr_converter.worker.request.urlopen", side_effect=[response, KeyboardInterrupt()]):
            with patch("spectarr_converter.worker.time.sleep") as sleep:
                with self.assertRaises(KeyboardInterrupt):
                    worker.run_forever(0.5)
        sleep.assert_called_once_with(1.0)

    def test_requests_and_uploads_wait_out_maintenance(self) -> None:
        api = HttpWorkerApi("http://spectarr.test")
        busy = HTTPError("http://spectarr.test", 503, "Maintenance", {}, io.BytesIO(b"busy"))
        accepted = MagicMock()
        accepted.__enter__.return_value.read.return_value = b'{"ok": true}'
        with patch("spectarr_converter.worker.time.sleep") as sleep:
            with patch("spectarr_converter.worker.request.urlopen", side_effect=[busy, accepted]):
                self.assertEqual(api.patch("/api/v1/jobs/1", {"progress": 0.5}), {"ok": True})
            connections = [Mock(), Mock()]
            for connection, status in zip(connections, (503, 201), strict=True):
                connection.getresponse.return_value = Mock(status=status, read=Mock(return_value=b'{"id": "a"}'))
            with tempfile.NamedTemporaryFile() as output:
                output.write(b"mzml")
                output.flush()
                with patch("spectarr_converter.worker.http.client.HTTPConnection", side_effect=connections):
                    self.assertEqual(api.upload_artifact("/upload", Path(output.name), {}), {"id": "a"})
        self.assertEqual(sleep.call_count, 2)

    def test_maintenance_wait_is_bounded(self) -> None:
        api = HttpWorkerApi("http://spectarr.test")
        busy = HTTPError("http://spectarr.test", 503, "Maintenance", {}, io.BytesIO(b"busy"))
        with patch("spectarr_converter.worker.MAINTENANCE_WAIT_SECONDS", 0.0):
            with patch("spectarr_converter.worker.request.urlopen", side_effect=[busy]):
                with self.assertRaises(WorkerApiError):
                    api.post("/api/v1/jobs/1/heartbeat")

    def test_http_authentication_errors_remain_fatal(self) -> None:
        worker = ApiConversionWorker(Mock(), Mock())
        worker.process_one = Mock(side_effect=WorkerApiError(401, "invalid worker token"))
        with self.assertRaisesRegex(WorkerApiError, "invalid worker token"):
            worker.run_forever(0.5)

    def test_run_forever_does_not_hide_non_connection_errors(self) -> None:
        worker = ApiConversionWorker(Mock(), Mock())
        worker.process_one = Mock(side_effect=RuntimeError("invalid worker token"))
        with self.assertRaisesRegex(RuntimeError, "invalid worker token"):
            worker.run_forever(0.5)

    def test_run_forever_stops_before_claiming_when_shutdown_is_requested(self) -> None:
        shutdown_event = threading.Event()
        shutdown_event.set()
        worker = ApiConversionWorker(Mock(), Mock(), shutdown_event=shutdown_event)
        worker.process_one = Mock()
        worker.run_forever(0.5)
        worker.process_one.assert_not_called()


if __name__ == "__main__":
    unittest.main()
