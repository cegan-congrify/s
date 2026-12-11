import logging
import pyarrow as pa

from dataclasses import dataclass, replace
from datetime import date
from functools import cached_property
from typing import ClassVar, Iterable

import duckdb
from duckdb import ColumnExpression, ConstantExpression, DuckDBPyRelation

from calcs.blocklist.extract import Extractor, ExtractorCustomerLevel, ExtractorTransactionLevel
from calcs.blocklist.sql_runner import materialize, run_query, run_sql


logger = logging.getLogger(__name__)


class BlocklistDataError(ValueError):
    pass


@dataclass(frozen=True, eq=False)
class BlocklistData:
    """One extract for one merchant and variable (e.g. BIN), and everything computed from it.
    Extract once with from_merchant and hand it down: nothing below re-queries ClickHouse.

    txn: one row per fraud_type, var_value, payment_date and dispute_date (the day the fraud
    became known; NULL for non-fraud), with num_payments and num_fraud. See sql/extract.sql."""

    txn: DuckDBPyRelation
    merchant_id: str
    var_name: str
    target: str = "number"

    N_FOLDS: ClassVar[int] = 5
    SAMPLES: ClassVar[tuple[str, ...]] = ("Train", "Validation", "Out-of-Time")
    TARGETS: ClassVar[dict[str, tuple[str, str]]] = {
        "number": ("num_payments", "num_fraud"),
        "value":  ("value_payments", "value_fraud"),
    }

    @classmethod
    def _construct(cls, extractor: Extractor, merchant_id: str, var_name: str, since: date | None = None,
                      client=None, target: str = "number") -> "BlocklistData":
        """Runs the ClickHouse extract. since: only payments on or after this date.
        target: "number" (payment counts, the default) or "value" (EUR amounts)."""
        extractor = extractor(var_name)
        tbl = cls.create_target(extractor.extract(merchant_id, since, client), target)
        return cls(duckdb.from_arrow(tbl), merchant_id, var_name, target)

    @classmethod
    def customer_level(cls, merchant_id: str, var_name: str, since: date | None = None,
                      client=None) -> "BlocklistData":
        return cls._construct(
            ExtractorCustomerLevel,
            merchant_id, 
            var_name, 
            since,
            client
        )

    @classmethod
    def transaction_level(cls, merchant_id: str, var_name: str, since: date | None = None,
                      client=None) -> "BlocklistData":
        return cls._construct(
            ExtractorTransactionLevel,
            merchant_id, 
            var_name, 
            since,
            client
        )

    #========================================
    # Views of the extract
    #========================================
    @cached_property
    def fraud_types(self) -> list[str]:
        rows = self.txn.project("fraud_type").distinct().order("fraud_type").fetchall()
        return [row[0] for row in rows]

    @cached_property
    def last_date(self) -> date:
        """The last payment date in the extract."""
        return self.txn.aggregate("max(payment_date::date)").limit(1).fetchall()[0][0]

    @cached_property
    def daily(self) -> DuckDBPyRelation:
        """One row per fraud_type, var_value and payment day, with the payments made that day
        and how many were ever found to be fraud. Read by sample_df.sql."""
        return self.txn.aggregate(
            "fraud_type, var_value, payment_date::date as payment_date, "
            "sum(num_payments) as num_payments, sum(num_fraud) as num_fraud",
            "fraud_type, var_value, payment_date::date",
        )

    def for_fraud_type(self, fraud_type: str) -> "BlocklistData":
        """A copy holding only fraud_type's rows (no new ClickHouse query)."""
        if fraud_type not in self.fraud_types:
            raise BlocklistDataError(f"fraud_type: {fraud_type} must be one of {self.fraud_types}")

        txn = self.txn.filter(ColumnExpression("fraud_type") == ConstantExpression(fraud_type))
        return replace(self, txn=txn)       # keeps merchant_id, var_name and target

    #========================================
    # Target
    #========================================
    @classmethod
    def create_target(cls, tbl: pa.Table, type: str) -> pa.Table:
        """Adds target_payments and target_fraud: copies of the counts ("number") or the EUR
        amounts ("value"), so everything downstream can read one pair of columns. Replaces
        them if they're already there. The copies share memory with the originals."""
        if type not in cls.TARGETS:
            raise BlocklistDataError(f"type must be one of {list(cls.TARGETS)}, got {type!r}")

        payments, fraud = cls.TARGETS[type]
        tbl = tbl.drop_columns([c for c in ("target_payments", "target_fraud") if c in tbl.column_names])
        return (tbl
                .append_column("target_payments", tbl[payments])
                .append_column("target_fraud",    tbl[fraud]))

    def with_target(self, type: str) -> "BlocklistData":
        """A copy using target type ("number" or "value"); no new ClickHouse query."""
        tbl = self.create_target(self.txn.to_arrow_table(), type)
        return replace(self, txn=duckdb.from_arrow(tbl), target=type)

    def use_number_target(self) -> "BlocklistData":
        return self.with_target("number")

    def use_value_target(self) -> "BlocklistData":
        return self.with_target("value")

    #========================================
    # Trailing rates
    #========================================
    def trailing_rates(self, trailing_days: int | Iterable[int], prior_strength: float = 0) -> DuckDBPyRelation:
        """Trailing payments, known fraud and fraud rate per var_value, day and trailing_days,
        with block_score (see sql/lookback_calcs.sql): the history the backtests run on."""
        if isinstance(trailing_days, int):
            trailing_days = [trailing_days]

        return run_sql("lookback_calcs.sql",
                       {"trailing_days": list(trailing_days), "prior_strength": prior_strength},
                       txn_df=self.txn)

    def snapshot(self, as_of: date, lookback_days: int, prior_strength: float = 0) -> DuckDBPyRelation:
        """Every var_value's trailing rates as of one day (see sql/snapshot.sql)."""
        return run_sql("snapshot.sql",
                       {"as_of": as_of, "lookback_days": lookback_days, "prior_strength": prior_strength},
                       txn_df=self.txn)

    #========================================
    # Sampling
    #========================================
    def sample_dim(self) -> DuckDBPyRelation:
        """Train / Validation / Out-of-Time label per fraud_type, var_value and payment day."""
        return run_sql("sample_df.sql", {"n_folds": self.N_FOLDS}, df=self.daily)

    def estimate_prior(self) -> dict[str, float | None]:
        """Empirical Bayes estimate of the shrinkage prior strength (alpha, in pseudo-payments)
        per fraud_type, from Train rows only. None where it's undefined (e.g. no fraud)."""
        train_rows = self.sample_dim().filter("dimension = 'Train'")
        rows = run_sql("estimate_prior.sql", df=train_rows).fetchall()

        out = {}
        for fraud_type, p, k, n, rho, alpha in rows:
            logger.info("[%s] prior: merchant rate=%s  var_values=%d  payments=%d  rho=%s  alpha=%s",
                        fraud_type, p, k, n, rho, alpha)
            out[fraud_type] = alpha
        return out

    def sample(self, table_df: DuckDBPyRelation) -> tuple[DuckDBPyRelation, DuckDBPyRelation, DuckDBPyRelation]:
        """Splits table_df (e.g. trailing_rates) into Train / Validation / Out-of-Time by
        var_value-day. Rows on days without payments drop out."""
        full = materialize(run_query("""
            select t.*, s.dimension
            from table_df as t
            inner join sample_dim as s using (fraud_type, var_value, payment_date)
        """, table_df=table_df, sample_dim=self.sample_dim()))

        train, validation, oot = (
            full.filter(ColumnExpression("dimension") == ConstantExpression(dim)).project("* exclude (dimension)")
            for dim in self.SAMPLES
        )
        return train, validation, oot
