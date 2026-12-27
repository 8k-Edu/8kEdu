"""8KE-25: the publishable key is public, so the schema must assume it is hostile.

Reads every migration in order and replays the grants, revokes, RLS and policies so the
assertions describe the final database rather than one file. No database is contacted.
"""
import re
import unittest
from pathlib import Path

MIGRATIONS = sorted(
    Path(__file__).resolve().parent.parent.glob("supabase/migrations/*.sql"))
CLIENTS = ("anon", "authenticated")
WRITES = {"INSERT", "UPDATE", "DELETE"}
ALL_PRIVILEGES = {"SELECT", "INSERT", "UPDATE", "DELETE", "TRUNCATE",
                  "REFERENCES", "TRIGGER"}

PRIVATE_TABLES = [
    "artifacts_pub", "concepts", "curriculum", "credit_ledger", "frames", "goals",
    "inference_cache", "learners", "mastery", "monitored_channels", "paths", "runs",
    "transcripts", "usage_events", "video_evals", "widget_events", "kg_concept", "kg_frame_link", "kg_edge",
    "kg_widget_prior", "topic_runs",
]


def _statements():
    for path in MIGRATIONS:
        body = "".join(line.split("--", 1)[0] + "\n"
                       for line in path.read_text().splitlines())
        for statement in body.split(";"):
            normalized = " ".join(statement.split()).lower()
            if normalized:
                yield normalized


def _privileges(text):
    text = re.sub(r"\([^)]*\)", "", text)
    found = set()
    for word in text.split(","):
        word = word.strip().upper()
        if word == "ALL":
            found |= ALL_PRIVILEGES
        elif word:
            found.add(word)
    return found


def _is_all(text):
    return re.sub(r"\([^)]*\)", "", text).strip().upper() == "ALL"


def _table_names(text):
    text = text.strip()
    if text.startswith("table "):
        text = text[len("table "):]
    return [name.strip().removeprefix("public.") for name in text.split(",")]


class Schema:
    def __init__(self):
        self.tables = set()
        self.rls = {}
        self.grants = {}
        self.policies = []
        self.default_privileges = {}
        for statement in _statements():
            self._apply(statement)

    def _privileges_for(self, table):
        return self.grants.setdefault(table, {role: set() for role in
                                              ("anon", "authenticated", "service_role")})

    def _apply(self, statement):
        created = re.match(r"create table (?:if not exists )?(public\.)?(\w+)", statement)
        if created:
            table = created.group(2)
            self.tables.add(table)
            self.rls[table] = False
            self._privileges_for(table)
            return

        rls = re.match(r"alter table (?:only )?(?:public\.)?(\w+) enable row level security",
                       statement)
        if rls:
            self.rls[rls.group(1)] = True
            return

        policy = re.match(
            r"create policy (\w+) on (?:public\.)?(\w+) for (\w+)"
            r"(?: to ((?:anon|authenticated|public)"
            r"(?:, ?(?:anon|authenticated|public))*))?", statement)
        if policy:
            roles = [r.strip() for r in (policy.group(4) or "public").split(",")]
            self.policies.append({"name": policy.group(1), "table": policy.group(2),
                                  "command": policy.group(3), "roles": roles,
                                  "sql": statement})
            return

        defaults = re.match(
            r"alter default privileges .*?\b(grant|revoke)\b (.+?) on "
            r"(tables|sequences|routines) (?:to|from) (.+)$", statement)
        if defaults:
            kind, roles = defaults.group(3), [
                role.strip() for role in defaults.group(4).split(",")]
            for role in roles:
                held = self.default_privileges.setdefault((kind, role), set())
                if defaults.group(1) == "grant":
                    held |= _privileges(defaults.group(2))
                elif _is_all(defaults.group(2)):
                    held.clear()
                else:
                    held -= _privileges(defaults.group(2))
            return

        change = re.match(r"(grant|revoke) (.+?) on (.+?) (to|from) (.+)$", statement)
        if not change:
            return
        held = _privileges(change.group(2))
        roles = [role.strip() for role in change.group(5).split(",")]
        target = change.group(3)
        if target.startswith("all "):
            affected = self.tables if target.startswith("all tables") else set()
        else:
            affected = set(_table_names(target))
        for table in affected & self.tables:
            for role in roles:
                if role not in self._privileges_for(table):
                    continue
                if change.group(1) == "grant":
                    self.grants[table][role] |= held
                elif _is_all(change.group(2)):
                    self.grants[table][role].clear()
                else:
                    self.grants[table][role] -= held


SCHEMA = Schema()


def policies_for(table, command):
    return [p for p in SCHEMA.policies
            if p["table"] == table and p["command"] == command]


class RLSIsOnTests(unittest.TestCase):
    def test_every_public_table_enables_rls(self):
        missing = sorted(table for table in SCHEMA.tables if not SCHEMA.rls[table])
        self.assertEqual(missing, [])

    def test_no_client_holds_a_write_without_a_policy(self):
        unbacked = []
        for table in sorted(SCHEMA.tables):
            for role in CLIENTS:
                for command in sorted(WRITES):
                    if command not in SCHEMA.grants[table][role]:
                        continue
                    allowed = any(role in p["roles"] or "public" in p["roles"]
                                  for p in policies_for(table, command.lower()))
                    if not allowed:
                        unbacked.append((table, role, command))
        self.assertEqual(unbacked, [])

    def test_no_client_can_truncate(self):
        offenders = sorted((table, role) for table in SCHEMA.tables for role in CLIENTS
                           if "TRUNCATE" in SCHEMA.grants[table][role])
        self.assertEqual(offenders, [])


class GrantTests(unittest.TestCase):
    def test_private_tables_are_unreachable_with_the_publishable_key(self):
        leaked = {table: {role: sorted(SCHEMA.grants[table][role]) for role in CLIENTS}
                  for table in PRIVATE_TABLES
                  if any(SCHEMA.grants[table][role] for role in CLIENTS)}
        self.assertEqual(leaked, {})

    def test_only_public_videos_and_votes_are_reachable_by_clients(self):
        reachable = sorted(table for table in SCHEMA.tables
                           if any(SCHEMA.grants[table][role] for role in CLIENTS))
        self.assertEqual(reachable, ["videos", "votes"])

    def test_signed_out_visitors_can_only_read(self):
        self.assertEqual(SCHEMA.grants["videos"]["anon"], {"SELECT"})
        self.assertEqual(SCHEMA.grants["votes"]["anon"], {"SELECT"})

    def test_videos_stay_readable_and_owner_editable(self):
        self.assertEqual(SCHEMA.grants["videos"]["authenticated"],
                         {"SELECT", "UPDATE", "DELETE"})

    def test_votes_are_insert_only_for_signed_in_callers(self):
        self.assertEqual(SCHEMA.grants["votes"]["authenticated"], {"SELECT", "INSERT"})
        self.assertNotIn("UPDATE", SCHEMA.grants["votes"]["authenticated"])
        self.assertNotIn("DELETE", SCHEMA.grants["votes"]["authenticated"])

    def test_new_tables_and_sequences_do_not_inherit_client_grants(self):
        inherited = {f"{kind}/{role}": sorted(value)
                     for (kind, role), value in SCHEMA.default_privileges.items()
                     if role in CLIENTS and value}
        self.assertEqual(inherited, {})


class VotePolicyTests(unittest.TestCase):
    def test_votes_has_one_read_and_one_insert_policy(self):
        commands = sorted(p["command"] for p in SCHEMA.policies if p["table"] == "votes")
        self.assertEqual(commands, ["insert", "select"])

    def test_a_vote_must_be_cast_as_the_caller(self):
        insert = policies_for("votes", "insert")
        self.assertEqual(len(insert), 1)
        self.assertEqual(insert[0]["roles"], ["authenticated"])
        self.assertIn("with check (voter = auth.uid()::text)", insert[0]["sql"])

    def test_vote_counts_are_publicly_readable(self):
        select = policies_for("votes", "select")
        self.assertEqual(len(select), 1)
        self.assertEqual(select[0]["roles"], ["anon", "authenticated"])
        self.assertIn("using (true)", select[0]["sql"])


if __name__ == "__main__":
    unittest.main()
