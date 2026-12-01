"""Connection to the catalog database.

It is deliberately not agent/db.py's connection: that one is production Supabase, and a bulk
import or a week of nightly collection must never land there by accident.
"""
import os
from pathlib import Path

import psycopg2
import psycopg2.extras

from agent.db import load_env

SCHEMA = Path(__file__).with_name("schema.sql")


class NotConfigured(RuntimeError):
    pass


def url() -> str:
    load_env()
    target = os.environ.get("KEDU_CATALOG_DB_URL", "").strip()
    if not target:
        raise NotConfigured("KEDU_CATALOG_DB_URL is not set")
    if target == os.environ.get("SUPABASE_DB_URL", "").strip():
        raise NotConfigured("KEDU_CATALOG_DB_URL points at production; refusing")
    return target


def connect():
    return psycopg2.connect(url(), connect_timeout=10,
                            cursor_factory=psycopg2.extras.RealDictCursor)


def apply_schema(c) -> None:
    with c.cursor() as cur:
        cur.execute(SCHEMA.read_text())
    c.commit()
