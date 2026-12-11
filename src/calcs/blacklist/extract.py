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
REQUIRED_COLUMNS = [
    "fraud_type", 
    "var_value", 
    "payment_date", 
    "dispute_date", 
    "num_payments", 
    "num_fraud", 
    "value_payments",
    "value_fraud"
    ]


@dataclass(frozen=True)
class Extractor:
    var_name: str
    sql_file: str

    def extract(self, merchant_id, since=None, client=None) -> pa.Table:
        from calcs.blacklist.dataset import BlacklistData

        client = client or get_clickhouse_client()
        tbl = client.query_arrow(read_sql(self.sql_file), parameters={
            "var_name": self.var_name,
            "merchant_id": merchant_id,
            "since": since or ALL_HISTORY,
            **Config.fraud_parameters(),
        })
        missing = [c for c in REQUIRED_COLUMNS if c not in tbl.column_names]
        if missing:
            raise ValueError(f"{self.sql_file} must return {REQUIRED_COLUMNS}; missing {missing}")
        
        #create target
        tbl = BlacklistData.create_target(tbl, "number")
        
        return tbl.select(REQUIRED_COLUMNS)


@dataclass(frozen=True)
class ExtractorCustomerLevel(Extractor):
    sql_file: str = "extract/customer_level.sql"


@dataclass(frozen=True)
class ExtractorTransactionLevel(Extractor):
    sql_file: str = "extract/transaction_level.sql"
