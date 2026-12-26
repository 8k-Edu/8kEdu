"""8KE-32: an ingest records who asked for it and how it went, without depending on it."""
import re
import unittest
from pathlib import Path
from unittest.mock import patch

import serve
from agent import db_rest

MIGRATION = next(Path(__file__).resolve().parent.parent.glob(
    "supabase/migrations/*_video_ownership.sql"))
SQL = MIGRATION.read_text().lower()
UID = "0b3f0c2e-8f0e-4c55-9d7c-3a1e2b4c5d6e"
OTHER = "1c4d9b7a-2e3f-4a6b-8c0d-5e7f9a1b3c5d"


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

    def test_rest_ingest_inserts_the_owner_source_and_status(self):
        with patch.object(db_rest, "_select", return_value=[]), \
                patch.object(db_rest, "_insert") as insert, \
                patch.object(db_rest, "_update") as update:
            db_rest.record_video("up-aaaaaaaaaaaa", owner=UID, source="upload",
                                 status="processing", title="Mine")
        insert.assert_called_once_with(
            "videos",
            {"video_id": "up-aaaaaaaaaaaa", "title": "Mine", "owner": UID,
             "source": "upload", "status": "processing"},
            prefer="return=minimal")
        update.assert_not_called()

    def test_rest_ingest_never_reassigns_an_existing_video(self):
        existing = [{"video_id": "kCc8FmEb1nY"}]
        with patch.object(db_rest, "_select", return_value=existing), \
                patch.object(db_rest, "_insert") as insert, \
                patch.object(db_rest, "_update") as update:
            db_rest.record_video("kCc8FmEb1nY", owner=UID, source="pipeline",
                                 status="ready", title="Lecture")
        insert.assert_not_called()
        update.assert_called_once_with(
            "videos", {"video_id": "kCc8FmEb1nY"}, {"status": "ready", "title": "Lecture"})


def _policy_bodies(sql):
    return {m.group(1): m.group(2) for m in re.finditer(
        r"create policy (\w+) on public\.videos(.*?);", sql, re.S)}


def _matches(expr, row, uid):
    expr = expr.strip()
    if expr.startswith("(") and expr.endswith(")"):
        expr = expr[1:-1]
    for sep, combine in ((" or ", any), (" and ", all)):
        parts = expr.split(sep)
        if len(parts) > 1:
            return combine(_matches(part, row, uid) for part in parts)
    column, _, value = expr.partition("=")
    wanted = uid if value.strip() == "auth.uid()" else value.strip().strip("'")
    return wanted is not None and row.get(column.strip()) == wanted


class Policy:
    """One `create policy` statement, evaluated the way Postgres would for a single row."""

    def __init__(self, body):
        found = re.search(r"\bfor (\w+)", body)
        assert found is not None, body
        self.command = found.group(1)
        self.using = self._clause(body, "using")
        self.check = self._clause(body, "with check") or self.using

    @staticmethod
    def _clause(body, keyword):
        found = re.search(rf"\b{keyword}\s*\((.*?)\)\s*(?:with check|$)", body, re.S)
        return found.group(1).strip() if found else None

    def allows(self, row, uid, after=None):
        if self.command == "insert":
            return _matches(self.check, row, uid)
        if self.command in ("select", "delete"):
            return _matches(self.using, row, uid)
        if self.command == "update":
            return (_matches(self.using, row, uid)
                    and _matches(self.check, after or row, uid))
        return False


POLICIES = {name: Policy(body) for name, body in _policy_bodies(SQL).items()}


def can(command, row, uid, after=None):
    return any(p.command == command and p.allows(row, uid, after) for p in POLICIES.values())


class RLSPolicyTests(unittest.TestCase):
    """The migration's predicates, read out of the SQL and evaluated against rows."""

    def test_weekly_pipeline_videos_stay_public(self):
        row = {"owner": None, "source": "pipeline", "status": "ready"}
        for uid in (None, UID, OTHER):
            self.assertTrue(can("select", row, uid))

    def test_an_upload_is_readable_only_by_its_owner(self):
        row = {"owner": UID, "source": "upload", "status": "processing"}
        self.assertTrue(can("select", row, UID))
        self.assertFalse(can("select", row, OTHER))
        self.assertFalse(can("select", row, None))

    def test_an_upload_whose_owner_is_gone_is_readable_by_no_one(self):
        row = {"owner": None, "source": "upload", "status": "ready"}
        for uid in (None, UID, OTHER):
            self.assertFalse(can("select", row, uid))

    def test_only_the_owner_can_rename_or_delete_an_upload(self):
        row = {"owner": UID, "source": "upload"}
        renamed = {**row, "title": "new"}
        self.assertTrue(can("update", row, UID, renamed))
        self.assertTrue(can("delete", row, UID))
        self.assertFalse(can("update", row, OTHER, {**row, "title": "new"}))
        self.assertFalse(can("delete", row, OTHER))

    def test_the_check_stops_a_row_moving_to_another_owner_or_to_pipeline(self):
        row = {"owner": UID, "source": "upload"}
        for hijack in ({**row, "owner": OTHER}, {**row, "source": "pipeline"}):
            self.assertFalse(can("update", row, UID, hijack))

    def test_a_pipeline_video_is_not_its_owner_s_to_edit(self):
        row = {"owner": UID, "source": "pipeline"}
        self.assertFalse(can("update", row, UID, {**row, "title": "x"}))
        self.assertFalse(can("delete", row, UID))

    def test_no_client_can_insert(self):
        self.assertNotIn("insert", POLICIES)
        self.assertFalse(can("insert", {"owner": UID, "source": "upload"}, UID))

    def test_only_the_title_column_is_writable_by_clients(self):
        self.assertIn("grant update (title) on public.videos to authenticated", SQL)

    def test_only_signed_in_users_can_edit_and_anonymous_readers_can_read(self):
        self.assertRegex(SQL, r"for select to anon, authenticated")
        self.assertRegex(SQL, r"for update to authenticated")
        self.assertRegex(SQL, r"for delete to authenticated")


class MigrationTests(unittest.TestCase):
    """The SQL is not applied in tests; these pin the properties the issue asks for."""

    sql = SQL

    def test_existing_rows_default_to_public_pipeline_videos(self):
        self.assertIn("source text not null default 'pipeline'", self.sql)
        self.assertIn("owner uuid references auth.users(id)", self.sql)

    def test_rls_is_on_with_public_pipeline_reads(self):
        self.assertIn("enable row level security", self.sql)
        self.assertRegex(self.sql, r"for select to anon, authenticated\s+using \(source = 'pipeline' or owner = auth\.uid\(\)\)")

    def test_clients_cannot_insert_or_truncate(self):
        self.assertIsNone(re.search(r"for insert", self.sql))
        self.assertIn("revoke truncate", self.sql)
        self.assertIn("revoke insert", self.sql)


if __name__ == "__main__":
    unittest.main()
