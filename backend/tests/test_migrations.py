"""Upgrade isolated SQLite files through the actual Alembic entry point."""
import os
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from app.database import Base
from app import models  # noqa: F401


class MigrationTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.file = Path(tmp.name) / "migration.db"
        self.db = sqlite3.connect(self.file)
        self.addCleanup(self.db.close)

    def alembic(self, *args, success=True):
        result = subprocess.run(
            [sys.executable, "-m", "alembic", *args], cwd=Path(__file__).resolve().parents[1],
            env={**os.environ, "DATABASE_URL": f"sqlite+aiosqlite:///{self.file}"},
            timeout=30, capture_output=True, text=True,
        )
        self.assertEqual(result.returncode == 0, success, result.stdout + result.stderr)
        return result.stderr

    def test_fresh_schema_matches_models(self):
        self.alembic("upgrade", "head")
        self.alembic("upgrade", "head")
        tables = {r[0] for r in self.db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        self.assertEqual(tables, set(Base.metadata.tables) | {"alembic_version"})
        self.alembic("check")

    def test_duplicate_legacy_responses_are_preserved(self):
        self.alembic("upgrade", "0001_baseline")
        # Simulate a database created with create_all before Alembic was used.
        self.db.execute("DELETE FROM alembic_version")
        self.db.executemany(
            """INSERT INTO questionnaire_responses
            (id, participant_id, questionnaire_id, question_id, phase, selected_option)
            VALUES (?, 'p', 'q', '1', 'pre_test', ?)""", [("first", "B"), ("second", "C")])
        self.db.commit()
        error = self.alembic("upgrade", "head", success=False)
        self.assertIn("Duplicate records in questionnaire_responses", error)
        rows = self.db.execute("SELECT selected_option FROM questionnaire_responses ORDER BY id").fetchall()
        self.assertEqual(rows, [("B",), ("C",)])
        self.assertFalse(self.db.execute("PRAGMA index_info(uq_sessions_round)").fetchall())
