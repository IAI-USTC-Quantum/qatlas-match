"""No network or credentials. Exercise the same query choices as a rolling upgrade."""
from dataclasses import asdict
from unittest.mock import MagicMock

from qatlas_match.matcher import PaperRow

import psycopg
import pytest

from qatlas_match.db import (
    PostgresMatchDB, _INDEXED_TITLE_SQL, _TITLE_INDEX_READY, _TITLE_SQL,
)


def database(ready):
    db = PostgresMatchDB("unused")
    db._conn = MagicMock(closed=False)
    cursor = db._conn.cursor.return_value.__enter__.return_value
    cursor.fetchone.return_value = {"ready": ready}
    cursor.fetchall.return_value = [
        asdict(PaperRow("qa_a", title="A B")),
        asdict(PaperRow("qa_b", title="B A")),
    ]
    return db, cursor


@pytest.mark.parametrize("ready,sql", [(False, _TITLE_SQL), (True, _INDEXED_TITLE_SQL)])
def test_optional_index_retains_candidate_bound(ready, sql):
    db, cursor = database(ready)
    rows, truncated = db.papers_by_title_tokens("A B", ["a", "b"], 1)
    assert [row.paper_id for row in rows] == ["qa_a"]
    assert truncated
    assert cursor.execute.call_args_list[0].args == (_TITLE_INDEX_READY,)
    assert cursor.execute.call_args.args[0] == sql
    assert cursor.execute.call_args.args[1]["limit"] == 2


def test_operator_can_remove_function_between_probe_and_lookup():
    db, cursor = database(True)
    cursor.execute.side_effect = [None, psycopg.errors.UndefinedFunction(), None]
    rows, truncated = db.papers_by_title_tokens("A B", ["a", "b"], 25)
    assert not truncated and len(rows) == 2
    assert [c.args[0] for c in cursor.execute.call_args_list] == [
        _TITLE_INDEX_READY, _INDEXED_TITLE_SQL, _TITLE_SQL,
    ]
