"""8KE-32: an ingest records who asked for it and how it went, without depending on it."""
import re
import unittest
from pathlib import Path
from unittest.mock import patch

import serve

MIGRATION = next(Path(__file__).resolve().parent.parent.glob(
    "supabase/migrations/*_video_ownership.sql"))
UID = "0b3f0c2e-8f0e-4c55-9d7c-3a1e2b4c5d6e"


class RecordingDB:
    def __init__(self, fail=False):
        self.calls, self.fail = [], fail

    def record_video(self, vid, owner=None, source="pipeline", status="processing", title=""):
        if self.fail:
            raise RuntimeError('column "owner" of relation "videos" does not exist')
        self.calls.append(("record", vid, owner, source, status))

    def set_video_status(self, vid, status):
        if self.fail:
            raise RuntimeError("no such column")
        self.calls.append(("status", vid, status))


class OwnershipTests(unittest.TestCase):
    def _run(self, db, ok):
        with patch.object(serve, "_db", db), \
                patch.object(serve, "_ingest_and_analyze", return_value=ok):
            serve._run_ingest("aaaaaaaaaaa", "u", 3, "vllm", owner=UID, source="upload")

    def test_a_successful_ingest_is_recorded_as_owned_and_ready(self):
        db = RecordingDB()
        self._run(db, True)
        self.assertEqual(db.calls, [("record", "aaaaaaaaaaa", UID, "upload", "processing"),
                                    ("status", "aaaaaaaaaaa", "ready")])

    def test_a_failed_ingest_is_marked_failed(self):
        db = RecordingDB()
        self._run(db, False)
        self.assertEqual(db.calls[-1], ("status", "aaaaaaaaaaa", "failed"))

    def test_a_database_without_the_migration_does_not_break_ingest(self):
        self._run(RecordingDB(fail=True), True)  # no exception

    def test_owner_comes_from_the_auth_handle(self):
        self.assertEqual(serve._owner_uid(f"auth-{UID}"), UID)
        self.assertIsNone(serve._owner_uid("8kedu-admin"))
        self.assertIsNone(serve._owner_uid("demo"))


class MigrationTests(unittest.TestCase):
    """The SQL is not applied in tests; these pin the properties the issue asks for."""

    sql = MIGRATION.read_text().lower()

    def test_existing_rows_default_to_public_pipeline_videos(self):
        self.assertIn("source text not null default 'pipeline'", self.sql)
        self.assertIn("owner uuid references auth.users(id)", self.sql)

    def test_rls_is_on_with_public_pipeline_reads(self):
        self.assertIn("enable row level security", self.sql)
        self.assertRegex(self.sql, r"for select to anon, authenticated\s+using \(source = 'pipeline' or owner is null or owner = auth\.uid\(\)\)")

    def test_clients_cannot_insert_or_truncate(self):
        self.assertIsNone(re.search(r"for insert", self.sql))
        self.assertIn("revoke truncate", self.sql)
        self.assertIn("revoke insert", self.sql)


if __name__ == "__main__":
    unittest.main()
