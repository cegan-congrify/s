from datetime import date, timedelta
from typing import Iterable

import numpy as np
import pandas as pd
from dataclasses import dataclass
from duckdb import ColumnExpression, ConstantExpression, DuckDBPyRelation

from calcs.blocklist.dataset import BlocklistData
from calcs.blocklist.spec import BlockListSpec
from calcs.blocklist.sql_runner import read_sql, run_query, run_sql

# Results classes
from calcs.blocklist.results.BlocklistFraudScoreThresholdStress import BlocklistFraudScoreThresholdStress
from calcs.blocklist.results.BlocklistFraudRateThresholdStress import BlocklistFraudRateThresholdStress
from calcs.blocklist.results.BlockListTimeSeries import BlockListTimeSeries


class BlockListValueError(ValueError):
    pass


class BlockListModel:
    """A trained blocklist (its spec) applied to some data. The spec is fixed until the next
    training run; the data can be anything for the same merchant and variable, e.g. the training
    extract for analysis, or a fresh daily extract for scoring (see for_scoring)."""

    def __init__(self, spec: BlockListSpec, data: BlocklistData):
        if (data.merchant_id, data.var_name) != (spec.merchant_id, spec.var_name):
            raise BlockListValueError(
                f"data is for {data.merchant_id} / {data.var_name}, "
                f"spec is for {spec.merchant_id} / {spec.var_name}"
            )
        if data.target != spec.target:
            data = data.with_target(spec.target)    # score on what the spec was trained on
        self.spec = spec
        self.scorer = spec.scorer
        self.data = data if data.fraud_types == [spec.fraud_type] else data.for_fraud_type(spec.fraud_type)

        # 30 days of validation unless updated
        self.validation_days = 30
        self._base_data = None

    @classmethod
    def for_scoring(cls, spec: BlockListSpec, as_of: date | None = None, client=None) -> "BlockListModel":
        """Extracts just the data needed to score as of as_of (default today): the
        spec.lookback_days days before it."""
        as_of = as_of or date.today()
        data = BlocklistData.from_merchant(spec.merchant_id, spec.var_name,
                                           since=as_of - timedelta(days=spec.lookback_days), client=client)
        return cls(spec, data)      # __init__ switches data to spec.target

    #========================================
    # Updater methods
    #========================================
    def update_validation_period(self, n) -> None:
        self.validation_days = n
        self._base_data = None

    #========================================
    # Lazy Load methods
    #========================================
    @property
    def base_data(self) -> DuckDBPyRelation:
        """The last validation_days of trailing rates, scored: what the backtests run on."""
        if self._base_data is None:
            df = self.data.trailing_rates(self.spec.lookback_days, self.spec.prior)

            cutoff = self.data.last_date - timedelta(days=self.validation_days)
            df = df.filter(ColumnExpression("payment_date") > ConstantExpression(cutoff))

            self._base_data = self.scorer.score_relation(df, "var_shrunk_fraud_rate", "fraud_score")

        return self._base_data

    #========================================
    # Static Methods
    #========================================
    @staticmethod
    def _apply_bl_fraud_rate(block_list_df, fraud_rate_thresholds: float | list[float]) -> DuckDBPyRelation:
        """
        Applies one or more fraud rate thresholds in a single query.
        """
        if isinstance(fraud_rate_thresholds, (int, float)):
            fraud_rate_thresholds = [fraud_rate_thresholds]

        fraud_rate_thresholds = [float(t) for t in fraud_rate_thresholds]

        if any(t < 0 or t > 1 for t in fraud_rate_thresholds):
            raise BlockListValueError("fraud_rate_threshold must be between 0 and 1")

        return run_sql("apply_blocklist_fraud_rate.sql",
                       {"fraud_rate_thresholds": fraud_rate_thresholds},
                       block_list_df=block_list_df)

    @staticmethod
    def _apply_bl_fraud_score(block_list_df, fraud_score_thresholds: float | list[float]) -> DuckDBPyRelation:
        """
        Applies one or more fraud score thresholds in a single query.
        """
        if isinstance(fraud_score_thresholds, (int, float)):
            fraud_score_thresholds = [fraud_score_thresholds]

        fraud_score_thresholds = [float(t) for t in fraud_score_thresholds]

        if any(t < 0 or t > 100 for t in fraud_score_thresholds):
            raise BlockListValueError("fraud_score_threshold must be between 0 and 100")

        return run_sql("apply_blocklist_fraud_score.sql",
                       {"fraud_score_thresholds": fraud_score_thresholds},
                       block_list_df=block_list_df)

    @staticmethod
    def _agg_blocklist(table_df: DuckDBPyRelation, groupby_col: str | Iterable[str]) -> DuckDBPyRelation:
        cols = [groupby_col] if isinstance(groupby_col, str) else list(groupby_col)
        query = read_sql("agg_blocklist.sql").format(groupby_cols=", ".join(cols))
        return run_query(query, table_df=table_df)

    @staticmethod
    def _agg_blocklist_df(table_df: DuckDBPyRelation, groupby_col: str | Iterable[str]) -> pd.DataFrame:
        return BlockListModel._agg_blocklist(table_df, groupby_col).df()

    #========================================
    # Analytical Methods
    #========================================
    def blocklist_time_series_fraud_rate(self, fraud_rate_threshold: float) -> BlockListTimeSeries:
        table_df = BlockListModel._apply_bl_fraud_rate(self.base_data, fraud_rate_threshold)
        out_df = BlockListModel._agg_blocklist_df(table_df, "payment_date")
        return self._result(BlockListTimeSeries, out_df)

    def blocklist_time_series_fraud_score(self, fraud_score_threshold: float) -> BlockListTimeSeries:
        table_df = BlockListModel._apply_bl_fraud_score(self.base_data, fraud_score_threshold)
        out_df = BlockListModel._agg_blocklist_df(table_df, "payment_date")
        return self._result(BlockListTimeSeries, out_df)

    def fraud_rate_threshold_stress(self, fraud_rate_thresholds: list[float] = None) -> BlocklistFraudRateThresholdStress:
        if fraud_rate_thresholds is None:
            fraud_rate_thresholds = np.round(np.arange(0, 1.05, 0.05), 2).tolist()

        table_df = BlockListModel._apply_bl_fraud_rate(self.base_data, fraud_rate_thresholds)
        agg_df = BlockListModel._agg_blocklist_df(table_df, "fraud_rate_threshold")

        return self._result(BlocklistFraudRateThresholdStress, agg_df)

    def fraud_score_threshold_stress(self, fraud_score_threshold: list[float] = None) -> BlocklistFraudScoreThresholdStress:
        if fraud_score_threshold is None:
            fraud_score_threshold = list(range(0, 105, 5))

        table_df = BlockListModel._apply_bl_fraud_score(self.base_data, fraud_score_threshold)
        agg_df = BlockListModel._agg_blocklist_df(table_df, "fraud_score_threshold")

        return self._result(BlocklistFraudScoreThresholdStress, agg_df)

    def _result(self, cls, df: pd.DataFrame):
        """Wraps df in a results class that remembers the model's target (its plot's default)."""
        out = cls(df)
        out.attrs["target"] = self.spec.target
        return out

    #========================================
    # Live Scores
    #========================================
    def snapshot(self, as_of: date | str | None = None) -> DuckDBPyRelation:
        """Every var_value's trailing rates and fraud_score as of as_of. Default: the day after
        the last payment in the data, i.e. today's scores for a daily extract."""
        as_of = pd.Timestamp(as_of).date() if as_of is not None else self.data.last_date + timedelta(days=1)
        rel = self.data.snapshot(as_of, self.spec.lookback_days, self.spec.prior)
        return self.scorer.score_relation(rel, "var_shrunk_fraud_rate", "fraud_score")

    def risk_scores(self, as_of: date | str | None = None) -> pd.DataFrame:
        """The merchant-facing table: every var_value with payments in the lookback window,
        riskiest first, as of as_of (see snapshot)."""
        df = self.snapshot(as_of).to_df()

        if df.empty:
            raise BlockListValueError(f"no payments in the {self.spec.lookback_days} days before {as_of}")

        lb = self.spec.lookback_days
        df = df[["var_value", "as_of_date", "var_trailing_payments", "var_trailing_fraud", "var_trailing_fraud_rate", "fraud_score"]]
        df["fraud_score"] = np.round(df["fraud_score"])

        # in the target's units
        payments, fraud, rate = {
            "number": ("Number of Payments", "Number of Fraudulent Transactions", "Fraud Rate"),
            "value":  ("Payment Value (EUR)", "Fraud Value (EUR)", "Fraud Value Rate"),
        }[self.spec.target]
        df = df.rename(columns={
            "var_value": self.data.var_name,
            "as_of_date": "Score Date",
            "var_trailing_payments": f"{payments} last {lb} days",
            "var_trailing_fraud": f"{fraud} last {lb} days",
            "var_trailing_fraud_rate": f"{rate} last {lb} days",
            "fraud_score": "Fraud Score",
        })
        return df.sort_values(by=["Fraud Score"])


@dataclass(frozen=True)
class BlockListModels:
    in_data: dict[str: BlockListModel]

    def get_fraud_type(self, fraud_type: str) -> BlockListModel:

        fraud_types = list(self.in_data.keys())
        if fraud_type not in fraud_types:
            raise BlockListValueError(f"fraud_type must be one of {fraud_types}")

        return self.in_data[fraud_type]
