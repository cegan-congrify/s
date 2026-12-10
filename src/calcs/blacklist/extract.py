"""The only module that queries ClickHouse.

Each variable (BIN, customer ID, ...) has its own extract script in sql/extract/, which can
read whatever tables it needs, but must return REQUIRED_COLUMNS: everything after the extract
depends only on those. To add a variable, write its script and add it to EXTRACTORS.
"""
from dataclasses import dataclass
from datetime import date

import pyarrow as pa

from calcs.blacklist.sql_runner import read_sql
from utils.clickhouse import get_clickhouse_client
from config import Config


# before any payment, so "since" is no filter at all
ALL_HISTORY = date(1970, 1, 1)

# one row per fraud_type, var_value, payment_date and dispute_date (the day the fraud became
# known; NULL for non-fraud), with the payments made and how many were fraud
REQUIRED_COLUMNS = ["fraud_type", "var_value", "payment_date", "dispute_date", "num_payments", "num_fraud"]


@dataclass(frozen=True)
class Extractor:
    """One variable's extract: a ClickHouse script taking {merchant_id:String} and {since:Date32}."""

    var_name: str       # stored in the spec, so a saved model finds its script again
    sql_file: str       # relative to sql/

    def extract(self, merchant_id: str, since: date | None = None, client=None) -> pa.Table:
        """since: only payments made on or after this date (default: all history). The daily
        scoring run only needs the last lookback_days, so it passes since to keep the query small."""
        client = client or get_clickhouse_client()
        tbl = client.query_arrow(
            read_sql(self.sql_file),
            parameters={
                "merchant_id": merchant_id,
                "since": since or ALL_HISTORY,
                **Config.fraud_parameters(),   # a script uses the ones it needs
            }
        )

        missing = [c for c in REQUIRED_COLUMNS if c not in tbl.column_names]
        if missing:
            raise ValueError(f"{self.sql_file} must return {REQUIRED_COLUMNS}; missing {missing}")
        return tbl.select(REQUIRED_COLUMNS)


EXTRACTORS: dict[str, Extractor] = {e.var_name: e for e in [
    Extractor("bin", "extract/bin.sql"),
    Extractor("payer_id", "extract/payer_id.sql")
]}


def get_extractor(var_name: str) -> Extractor:
    if var_name not in EXTRACTORS:
        raise ValueError(f"no extract for var_name {var_name!r}; available: {sorted(EXTRACTORS)}")
    return EXTRACTORS[var_name]
