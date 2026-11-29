import io
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient
from psycopg.types.json import Jsonb
from support.postgres import IsolatedSchema, requires_postgres

from clip_factory.app.api import create_app
from clip_factory.app.pipeline.preparation import PreparedSource
from clip_factory.app.pipeline.stages import StageActions
from clip_factory.app.settings import ServiceSettings
from clip_factory.features.api.routes import public_data
from clip_factory.features.editorial import EvidencePacket
from clip_factory.features.imports import SourceCredit, SourceRegistrar
from clip_factory.features.jobs import JobQueue
from clip_factory.features.processing import Transcript
from clip_factory.features.storage import FilesystemArtifactStore

TEST_TOKEN = "test-owner-token-" + "x" * 32
TEST_UPLOAD_LIMIT = 512


@requires_postgres
class ApiTests(unittest.TestCase):
    def setUp(self) -> None:
        self.isolated = IsolatedSchema("api_test")
        self.db = self.isolated.db
        self.temporary = tempfile.TemporaryDirectory()
        root = Path(self.temporary.name)
        self.settings = ServiceSettings(
            database_url=self.isolated.dsn,
            api_token=TEST_TOKEN,
            artifact_root=root / "artifacts",
            work_root=root / "work",
            upload_limit_bytes=TEST_UPLOAD_LIMIT,
        )
        self.client = TestClient(create_app(self.settings, self.db), raise_server_exceptions=False)
        self.client.__enter__()
        self.headers = {"Authorization": f"Bearer {TEST_TOKEN}"}

    def tearDown(self) -> None:
        self.client.__exit__(None, None, None)
        self.isolated.close()
        self.temporary.cleanup()

    def submit(self, url: str = "https://youtu.be/iatsOnNoLiI") -> dict[str, object]:
        response = self.client.post(
            "/v1/imports",
            headers={**self.headers, "Idempotency-Key": "first"},
            json={"url": url, "model": "gpt-5"},
        )
        self.assertEqual(response.status_code, 202, response.text)
        return response.json()

    def fixture_run(self, content: bytes = b"fixture", key: str = "fixture") -> dict[str, object]:
        return SourceRegistrar(
            JobQueue(self.db),
            FilesystemArtifactStore(self.settings.artifact_root, self.settings.storage_limit_bytes),
            self.settings.work_root,
        ).submit_stream(
            io.BytesIO(content),
            SourceCredit("Fixture", "https://example.com/video"),
            "gpt-5",
            key,
        )

    def test_auth_precedes_parsing_and_docs_are_disabled(self) -> None:
        for route in ("/v1/imports", "/v1/events", "/v1/unknown", "/v1"):
            response = self.client.post(route, content=b"invalid multipart")
            self.assertEqual(response.status_code, 401)
            self.assertEqual(response.json(), {"detail": "Unauthorized"})
        self.assertEqual(self.client.get("/health/live").json(), {"status": "live"})
        self.assertEqual(self.client.get("/health/ready").json(), {"status": "ready"})
        for route in ("/docs", "/redoc", "/openapi.json"):
            self.assertEqual(self.client.get(route).status_code, 404)

    def test_live_controls_share_owner_boundary_and_expose_observation_state(self) -> None:
        for route in ("/v1/live/status", "/v1/watches"):
            self.assertEqual(self.client.get(route).status_code, 401)
        config = {
            "provider": "youtube",
            "channel_id": "@fixture",
            "creator": "Fixture",
            "model": "test-model",
            "allowed_categories": ["Grand Theft Auto VI"],
        }
        response = self.client.post("/v1/watches", headers=self.headers, json=config)
        self.assertEqual(response.status_code, 201, response.text)
        watch_id = response.json()["id"]
        self.assertEqual(
            self.client.post("/v1/watches", headers=self.headers, json=config).json()["id"],
            watch_id,
        )
        response = self.client.post(
            f"/v1/watches/{watch_id}/state",
            headers=self.headers,
            json={"enabled": False, "scope": "candidates"},
        )
        self.assertEqual(response.status_code, 200)
        self.assertFalse(response.json()["candidate_enabled"])
        self.assertTrue(response.json()["enabled"])
        status = self.client.get("/v1/live/status", headers=self.headers)
        self.assertEqual(status.status_code, 200, status.text)
        self.assertTrue(status.json()["watches"][0]["stale"])
        self.assertEqual(status.json()["chat_capability"], "anonymous_live_chat")
        self.assertEqual(status.json()["sessions"], [])
        self.assertNotIn("lease_token", status.text)
        self.assertNotIn(str(self.settings.work_root), status.text)

    def test_live_controls_reject_unsafe_configuration_without_echoing_it(self) -> None:
        config = {
            "provider": "youtube",
            "channel_id": "https://secret.example/",
            "creator": "Fixture",
            "model": "test-model",
        }
        response = self.client.post("/v1/watches", headers=self.headers, json=config)
        self.assertEqual(response.status_code, 422)
        self.assertNotIn("secret.example", response.text)
        response = self.client.post(
            "/v1/watches/missing/state", headers=self.headers, json={"enabled": False}
        )
        self.assertEqual(response.status_code, 404)

    def test_url_import_rejects_unsupported_targets_and_windows(self) -> None:
        for payload in (
            {"url": "https://secret.example/video"},
            {"url": "https://www.youtube.com@secret.example/watch?v=iatsOnNoLiI"},
            {"url": "https://www.twitch.tv/videos/123", "end_ms": 120001},
        ):
            response = self.client.post(
                "/v1/imports",
                headers={**self.headers, "Idempotency-Key": "invalid"},
                json={"model": "gpt-5", **payload},
            )
            self.assertEqual(response.status_code, 422)
            self.assertNotIn("secret.example", response.text)

    def test_wrong_and_duplicate_bearers_fail_before_parsing(self) -> None:
        for headers in [
            {"Authorization": "Bearer " + "z" * 40},
            [("Authorization", "Bearer " + TEST_TOKEN), ("Authorization", "Bearer " + TEST_TOKEN)],
        ]:
            with self.subTest(headers=headers):
                response = self.client.post(
                    "/v1/imports", headers=headers, content=b"invalid multipart"
                )
                self.assertEqual(response.status_code, 401)

    def test_submission_idempotency_conflict_and_cancellation(self) -> None:
        run = self.submit()
        self.assertEqual(
            self.submit("https://www.youtube.com/watch?v=iatsOnNoLiI&si=abc")["id"], run["id"]
        )
        self.assertEqual(
            run["source_metadata"]["video_link"]["url"],
            "https://www.youtube.com/watch?v=iatsOnNoLiI",
        )
        response = self.client.post(
            "/v1/imports",
            headers={**self.headers, "Idempotency-Key": "first"},
            json={"url": "https://www.twitch.tv/videos/123", "model": "gpt-5"},
        )
        self.assertEqual(response.status_code, 409)
        response = self.client.get(f"/v1/jobs/{run['id']}", headers=self.headers)
        self.assertEqual(response.status_code, 200)
        for field in ("snapshot", "context", "lease_token"):
            self.assertNotIn(field, response.json())
        self.assertEqual(
            self.client.post(f"/v1/jobs/{run['id']}/cancel", headers=self.headers).status_code, 200
        )
        self.assertEqual(
            self.client.get(f"/v1/jobs/{run['id']}", headers=self.headers).json()["state"],
            "cancelled",
        )

    def test_url_source_is_registered_by_prepare_under_the_job_lease(self) -> None:
        run = self.submit()
        queue = JobQueue(self.db)
        claim = queue.claim("manual-test")
        self.assertIsNotNone(claim)
        workspace = self.settings.work_root / "attempt"
        workspace.mkdir(parents=True)

        def fetch(request, path, byte_limit):
            self.assertEqual(request.url, "https://www.youtube.com/watch?v=iatsOnNoLiI")
            path.write_bytes(b"source media")
            return SourceCredit("Fixture", request.url, request.start_ms)

        with (
            patch("clip_factory.app.pipeline.stages.fetch_video_window", side_effect=fetch),
            patch("clip_factory.app.pipeline.stages.import_source", return_value="a" * 64),
            patch("clip_factory.app.pipeline.stages.prepare_packet") as prepare,
        ):
            actions = StageActions(queue, self.settings, claim, workspace)
            actions.artifacts.store.path_for("a" * 64).write_bytes(b"source manifest")
            packet = EvidencePacket(
                packet_id="fixture",
                duration_ms=1000,
                source_credit={},
                transcript=[],
                frames=[],
                candidates=[],
            )
            prepare.return_value = PreparedSource(
                packet,
                workspace / "source",
                Transcript(source_digest="a" * 64, producer="fixture", words=[]),
            )
            outcome = actions.execute()
        self.assertTrue(
            queue.complete(
                claim["id"],
                claim["lease_token"],
                outcome["result"],
                outcome["artifacts"],
                outcome["next_stage"],
            )
        )
        updated = queue.get_run(run["id"])
        self.assertEqual(updated["source_metadata"]["credit"]["creator"], "Fixture")
        digest = updated["source_metadata"]["media_artifact_id"]
        response = self.client.get(f"/v1/artifacts/{digest}", headers=self.headers)
        self.assertEqual(response.content, b"source media")
        self.assertEqual(self.submit()["id"], run["id"])
        self.assertEqual([job["stage"] for job in updated["jobs"]], ["prepare", "select"])

    def test_registered_artifact_range_and_unregistered_file_denial(self) -> None:
        run = self.fixture_run(b"0123456789")
        artifacts = run["source_metadata"]["artifacts"]
        artifact_id = next(item["id"] for item in artifacts if item["kind"] == "source")
        response = self.client.get(
            f"/v1/artifacts/{artifact_id}", headers={**self.headers, "Range": "bytes=2-5"}
        )
        self.assertEqual(response.status_code, 206)
        self.assertEqual(response.content, b"2345")
        unregistered = "a" * 64
        (self.settings.artifact_root / unregistered).write_bytes(b"private")
        self.assertEqual(
            self.client.get(f"/v1/artifacts/{unregistered}", headers=self.headers).status_code, 404
        )
        self.assertEqual(
            self.client.get("/v1/artifacts/not-an-id", headers=self.headers).status_code, 404
        )

    def test_review_requires_current_exact_revision(self) -> None:
        run = self.fixture_run()
        artifact_id = run["source_metadata"]["artifacts"][0]["id"]
        with self.db.connection() as connection:
            row = connection.execute(
                "INSERT INTO clip_revisions(run_id,revision,artifact_id,decision,technical) "
                "VALUES(%s,0,%s,%s,%s) RETURNING id",
                (run["id"], artifact_id, Jsonb({"title": "clip"}), Jsonb({})),
            ).fetchone()
            revision_id = row["id"]
            connection.execute(
                "UPDATE runs SET state='succeeded',current_revision_id=%s WHERE id=%s",
                (revision_id, run["id"]),
            )
        path = f"/v1/clips/{run['id']}/reviews"
        self.assertEqual(
            self.client.post(
                path,
                headers=self.headers,
                json={"expected_revision_id": revision_id + 1, "action": "approve"},
            ).status_code,
            409,
        )
        self.assertEqual(
            self.client.post(
                path,
                headers=self.headers,
                json={"expected_revision_id": revision_id, "action": "approve"},
            ).status_code,
            200,
        )
        clip = self.client.get(f"/v1/clips/{run['id']}", headers=self.headers).json()
        self.assertEqual(clip["approved_revision_id"], revision_id)

    def test_gallery_shows_and_filters_where_clips_are_published(self) -> None:
        runs = [self.fixture_run(name.encode(), key=name) for name in ("Posted", "Not posted")]
        with self.db.connection() as connection:
            for run in runs:
                row = connection.execute(
                    "INSERT INTO clip_revisions(run_id, revision, artifact_id, decision, technical) "
                    "VALUES (%s, 0, %s, %s, '{}') RETURNING id",
                    (
                        run["id"],
                        run["source_metadata"]["artifacts"][0]["id"],
                        Jsonb({"title": run["id"]}),
                    ),
                ).fetchone()
                assert row is not None
                connection.execute(
                    "UPDATE runs SET state='succeeded', current_revision_id=%s WHERE id=%s",
                    (row["id"], run["id"]),
                )
                run["revision_id"] = row["id"]
            channel = connection.execute(
                "INSERT INTO publishing_channels(provider,channel_id,title,client_mode,client_key) "
                "VALUES('youtube','UC1','Night','clipfarm','clipfarm') RETURNING id"
            ).fetchone()
            assert channel is not None
            connection.execute(
                "INSERT INTO publications(run_id,revision_id,artifact_id,channel_id,idempotency_key,metadata,state) "
                "VALUES(%s,%s,%s,%s,'k','{}','published')",
                (
                    runs[0]["id"],
                    runs[0]["revision_id"],
                    runs[0]["source_metadata"]["artifacts"][0]["id"],
                    channel["id"],
                ),
            )

        def get(**params: str) -> dict[str, dict]:
            response = self.client.get("/v1/clips/gallery", params=params, headers=self.headers)
            self.assertEqual(response.status_code, 200, response.text)
            return {clip["run_id"]: clip for clip in response.json()}

        everything = get()
        self.assertEqual(everything[runs[0]["id"]]["published_on"], ["youtube"])
        self.assertEqual(everything[runs[1]["id"]]["published_on"], [])
        self.assertEqual(list(get(publication="published")), [runs[0]["id"]])
        self.assertNotIn(runs[0]["id"], get(publication="not_published"))

    def test_gallery_filters_apply_before_pagination(self) -> None:
        fixtures = [
            ("Night 100% replay", 12_000, "2026-09-02T00:00:00+00:00", "keep"),
            ("Night 100% highlights", 20_000, "2026-09-01T00:00:00+00:00", "keep"),
            ("Night 100X replay", 12_000, "2026-09-02T00:00:00+00:00", "keep"),
            ("Night 100% changes", 12_000, "2026-09-04T00:00:00+00:00", "changes_requested"),
        ]
        runs = [self.fixture_run(title.encode(), key=title) for title, *_ in fixtures]
        with self.db.connection() as connection:
            for run, (title, duration, timestamp, disposition) in zip(runs, fixtures, strict=True):
                artifact_id = run["source_metadata"]["artifacts"][0]["id"]
                row = connection.execute(
                    "INSERT INTO clip_revisions(run_id, revision, artifact_id, decision, technical, created_at) "
                    "VALUES (%s, 0, %s, %s, %s, %s) RETURNING id",
                    (
                        run["id"],
                        artifact_id,
                        Jsonb({"title": title}),
                        Jsonb({"duration_ms": duration}),
                        timestamp,
                    ),
                ).fetchone()
                assert row is not None
                connection.execute(
                    "UPDATE runs SET state='succeeded', disposition=%s, current_revision_id=%s WHERE id=%s",
                    (disposition, row["id"], run["id"]),
                )

        def get(**params: str | int) -> list[dict]:
            response = self.client.get("/v1/clips/gallery", params=params, headers=self.headers)
            self.assertEqual(response.status_code, 200, response.text)
            return response.json()

        filters = {"q": "night 100%", "status": "review", "limit": 1}
        newest = get(**filters)[0]
        self.assertEqual(newest["run_id"], runs[0]["id"])
        self.assertEqual(
            get(**filters, cursor_at=newest["created_at"], cursor_id=newest["current_revision_id"])[
                0
            ]["run_id"],
            runs[1]["id"],
        )
        oldest = get(**filters, sort="oldest")[0]
        self.assertEqual(oldest["run_id"], runs[1]["id"])
        self.assertEqual(
            get(
                **filters,
                sort="oldest",
                cursor_at=oldest["created_at"],
                cursor_id=oldest["current_revision_id"],
            )[0]["run_id"],
            runs[0]["id"],
        )
        subset = get(
            q="night 100%",
            status="review",
            max_duration_ms=15_000,
            rendered_from="2026-09-01T00:00:00+00:00",
            rendered_before="2026-09-03T00:00:00+00:00",
        )
        self.assertEqual([clip["run_id"] for clip in subset], [runs[0]["id"]])
        tied = get(status="review", limit=1)[0]
        self.assertEqual(tied["run_id"], runs[2]["id"])
        self.assertEqual(
            get(
                status="review",
                limit=1,
                cursor_at=tied["created_at"],
                cursor_id=tied["current_revision_id"],
            )[0]["run_id"],
            runs[0]["id"],
        )
        invalid = self.client.get("/v1/clips/gallery?cursor_id=1", headers=self.headers)
        self.assertEqual(invalid.status_code, 422)

        # A recording's clips are the ones made from its picked moments.
        with self.db.connection() as connection:
            connection.execute(
                "INSERT INTO recording_scans (id,idempotency_key,url,model,state,detector,max_candidates) "
                "VALUES ('rec','rec','https://www.youtube.com/watch?v=iatsOnNoLiI','fixture','ready','{}',10)"
            )
            connection.execute(
                "INSERT INTO scan_candidates (scan_id,start_ms,end_ms,anchor_ms,strength,evidence,preview_url,state,run_id) "
                "VALUES ('rec',0,10000,5000,9,'{}','https://www.youtube.com/watch?v=iatsOnNoLiI','queued',%s)",
                (runs[1]["id"],),
            )
        self.assertEqual([clip["run_id"] for clip in get(scan_id="rec")], [runs[1]["id"]])

    def test_recording_library_filters_and_pages_same_timestamp_rows(self) -> None:
        with self.db.connection() as connection:
            connection.execute(
                "INSERT INTO streamer_profiles (id,name,name_key) VALUES ('streamer-one','Night Channel','night channel')"
            )
            for scan_id, provider, state, profile in (
                ("a", "www.youtube.com/watch?v=iatsOnNoLiI", "ready", "streamer-one"),
                ("b", "www.youtube.com/watch?v=iatsOnNoLiI", "ready", "streamer-one"),
                ("c", "www.twitch.tv/videos/1234", "scanning", None),
                ("d", "www.youtube.com/watch?v=iatsOnNoLiI", "failed", None),
            ):
                connection.execute(
                    "INSERT INTO recording_scans (id,idempotency_key,url,model,state,profile_id,"
                    "detector,max_candidates,created_at) VALUES (%s,%s,%s,'fixture',%s,%s,'{}',10,'2026-11-18T00:00:00Z')",
                    (scan_id, scan_id, f"https://{provider}", state, profile),
                )
            connection.execute("UPDATE recording_scans SET deleted_at=now() WHERE id='d'")

        def get(**params: str | int) -> list[dict]:
            response = self.client.get("/v1/scans/library", params=params, headers=self.headers)
            self.assertEqual(response.status_code, 200, response.text)
            return response.json()

        filters = {"q": "night channel", "provider": "youtube", "state": "ready", "limit": 1}
        first = get(**filters)[0]
        self.assertEqual(first["id"], "b")
        next_page = get(**filters, cursor_at=first["created_at"], cursor_id=first["id"])
        self.assertEqual([scan["id"] for scan in next_page], ["a"])
        self.assertEqual(get(**filters, sort="oldest")[0]["id"], "a")
        self.assertEqual([scan["id"] for scan in get(unassigned="true", state="active")], ["c"])
        self.assertEqual(get(state="failed"), [])
        invalid = self.client.get("/v1/scans/library?cursor_id=b", headers=self.headers)
        self.assertEqual(invalid.status_code, 422)
        invalid_text = self.client.get("/v1/scans/library?q=%00", headers=self.headers)
        self.assertEqual(invalid_text.status_code, 422)

    def test_limits_missing_commands_and_validation_do_not_expose_input(self) -> None:
        response = self.client.post(
            "/v1/imports",
            headers={**self.headers, "Idempotency-Key": "large"},
            data={
                "creator": "Creator",
                "original_url": "https://example.com/video",
                "model": "gpt-5",
            },
            files={"file": ("large.mp4", b"x" * (TEST_UPLOAD_LIMIT + 1))},
        )
        self.assertEqual(response.status_code, 422)
        response = self.client.post(
            "/v1/imports",
            headers=self.headers,
            content=iter([b"x" * (1024 * 1024), b"y" * 1024]),
        )
        self.assertEqual(response.status_code, 413)
        for route in ("/v1/jobs/missing", "/v1/clips/missing"):
            self.assertEqual(self.client.get(route, headers=self.headers).status_code, 404)
        response = self.client.post(
            "/v1/clips/missing/reviews",
            headers=self.headers,
            json={"expected_revision_id": "secret-value", "action": "approve"},
        )
        self.assertEqual(response.status_code, 422)
        self.assertNotIn("secret-value", response.text)


class PublicSerializationTests(unittest.TestCase):
    def test_embedded_url_credentials_are_private(self) -> None:
        self.assertEqual(public_data("https://user:private@example.com/video"), "[private]")


if __name__ == "__main__":
    unittest.main()
