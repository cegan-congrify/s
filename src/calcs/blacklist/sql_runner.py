"""Runs the SQL files in sql/ against named DuckDB inputs."""
from pathlib import Path

import duckdb
from duckdb import DuckDBPyRelation


SQL_DIR = Path(__file__).parent / "sql"


def read_sql(name: str) -> str:
    return (SQL_DIR / name).read_text()


def run_query(query: str, params: dict | None = None, **inputs) -> DuckDBPyRelation:
    """Runs query with each keyword argument visible to it as a table of that name, e.g.
        run_query("select * from txn_df", txn_df=rel)

    DuckDB finds Python objects by name only in the frame that calls it, so the query runs in a
    namespace holding exactly `inputs`. They're bound when the query is built, so a later call
    can't change an earlier result (a named view could: DuckDB reads views at run time).
    """
    namespace = dict(inputs)
    namespace["_query"], namespace["_params"] = query, params
    exec("_out = _duckdb.sql(_query, params=_params)", {"_duckdb": duckdb}, namespace)
    return namespace["_out"]


def run_sql(name: str, params: dict | None = None, **inputs) -> DuckDBPyRelation:
    """Runs sql/<name>; see run_query."""
    return run_query(read_sql(name), params, **inputs)


def materialize(rel: DuckDBPyRelation) -> DuckDBPyRelation:
    """Runs rel once and keeps the result in memory, so relations built on it don't rerun it."""
    return duckdb.from_arrow(rel.to_arrow_table())
