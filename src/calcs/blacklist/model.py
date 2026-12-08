import duckdb
import pandas as pd
import numpy as np

from pathlib import Path
from duckdb import DuckDBPyRelation, ColumnExpression, ConstantExpression
from typing import Iterable
from dataclasses import dataclass
from datetime import timedelta

# Results classes
from calcs.blacklist.results.BlacklistFraudScoreThresholdStress import BlacklistFraudScoreThresholdStress
from calcs.blacklist.results.BlacklistFraudRateThresholdStress import BlacklistFraudRateThresholdStress
from calcs.blacklist.results.BlackListTimeSeries import BlackListTimeSeries
from calcs.blacklist.base import BlackListDataExtractionBase, ScoringMacro


class BlackListValueError(ValueError):
    pass



@dataclass(frozen=True)
class ModelSpec:
    extractor_cls: type[BlackListDataExtractionBase]   # the class itself, not an instance
    merchant_id: str
    lookback_days: int
    scoring: ScoringMacro
    fraud_type: str
    prior: float

    def build(self) -> BlackListDataExtractionBase:
        return self.extractor_cls(self.merchant_id)

    def build_filtered(self) -> BlackListDataExtractionBase:
        return self.extractor_cls(self.merchant_id).filter_fraud_type(self.fraud_type)



class BlackListModel:
    """A trained blacklist for one fraud_type: the data it runs on, its lookback and its scoring."""

    def __init__(self, specs: ModelSpec):
        self.specs = specs

        # 30 days of validation unless updated
        self.validation_days = 30
        self._base_data = None

        self.data = self.specs.build_filtered()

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

        if self._base_data is None:
            df = self.data.get_blacklist_df(self.specs.lookback_days, self.specs.prior)

            last_date = df.max("processed_on_date").limit(1).fetchall()[0][0]
            cutoff = last_date - timedelta(days=self.validation_days)
            df = df.filter(ColumnExpression("processed_on_date") > ConstantExpression(cutoff))

            self._base_data = self.specs.scoring.rate_to_score_duck(df, "var_shrunk_fraud_rate", "fraud_score")

        return self._base_data

    #========================================
    # Static Methods
    #========================================
    @staticmethod
    def _apply_bl_fraud_rate(black_list_df, fraud_rate_thresholds: float | list[float]) -> DuckDBPyRelation:
        """
        Applies one or more fraud rate thresholds in a single query.
        """
        if isinstance(fraud_rate_thresholds, (int, float)):
            fraud_rate_thresholds = [fraud_rate_thresholds]
            
        fraud_rate_thresholds = [float(t) for t in fraud_rate_thresholds]

        if any(t < 0 or t > 1 for t in fraud_rate_thresholds):
            raise BlackListValueError("fraud_rate_threshold must be between 0 and 1")

        sql = Path("src/calcs/blacklist/sql/apply_blacklist_fraud_rate.sql").read_text()
        return duckdb.sql(sql, params={
            "fraud_rate_thresholds": fraud_rate_thresholds,
        })

    @staticmethod
    def _apply_bl_fraud_score(black_list_df, fraud_score_thresholds: float | list[float]) -> DuckDBPyRelation:
        """
        Applies one or more fraud rate thresholds in a single query.
        """
        if isinstance(fraud_score_thresholds, (int, float)):
            fraud_score_thresholds = [fraud_score_thresholds]
            
        fraud_score_thresholds = [float(t) for t in fraud_score_thresholds]

        if any(t < 0 or t > 100 for t in fraud_score_thresholds):
            raise BlackListValueError("fraud_score_threshold must be between 0 and 1")

        sql = Path("src/calcs/blacklist/sql/apply_blacklist_fraud_score.sql").read_text()
        return duckdb.sql(sql, params={
            "fraud_score_thresholds": fraud_score_thresholds,
        })

    @staticmethod
    def _agg_blacklist(table_df: DuckDBPyRelation, groupby_col: str | Iterable[str]) -> DuckDBPyRelation:
        cols = [groupby_col] if isinstance(groupby_col, str) else list(groupby_col)
        sql = Path("src/calcs/blacklist/sql/agg_blacklist.sql").read_text()
        return duckdb.sql(sql.format(groupby_cols=", ".join(cols)))

    @staticmethod
    def _agg_blacklist_df(table_df: DuckDBPyRelation, groupby_col: str | Iterable[str]) -> DuckDBPyRelation:
        return BlackListModel._agg_blacklist(table_df, groupby_col).df()

    #========================================
    # Analytical Methods
    #========================================
    def blacklist_time_series_fraud_rate(self, fraud_rate_threshold: float) -> pd.DataFrame:
        """
        """
        table_df = BlackListModel._apply_bl_fraud_rate(self.base_data, fraud_rate_threshold)
        out_df = BlackListModel._agg_blacklist_df(table_df, "processed_on_date")
        return BlackListTimeSeries(out_df)

    def blacklist_time_series_fraud_score(self, fraud_score_threshold: float) -> pd.DataFrame:
        """
        """
        table_df = BlackListModel._apply_bl_fraud_score(self.base_data, fraud_score_threshold)
        out_df = BlackListModel._agg_blacklist_df(table_df, "processed_on_date")
        return BlackListTimeSeries(out_df)

    def fraud_rate_threshold_stress(self, fraud_rate_thresholds: list[float] = None) -> pd.DataFrame:
        """
        """
        if fraud_rate_thresholds is None:
            fraud_rate_thresholds = np.round(np.arange(0, 1.05, 0.05), 2).tolist()

        table_df = BlackListModel._apply_bl_fraud_rate(self.base_data, fraud_rate_thresholds)
        agg_df = BlackListModel._agg_blacklist_df(table_df, "fraud_rate_threshold")

        return BlacklistFraudRateThresholdStress(agg_df)

    def fraud_score_threshold_stress(self, fraud_score_threshold: list[float] = None) -> pd.DataFrame:
        """
        """
        if fraud_score_threshold is None:
            fraud_score_threshold = list(range(0, 105, 5))

        table_df = BlackListModel._apply_bl_fraud_score(self.base_data, fraud_score_threshold)
        agg_df = BlackListModel._agg_blacklist_df(table_df, "fraud_score_threshold")

        return BlacklistFraudScoreThresholdStress(agg_df)

    #========================================
    # Live Analytical Methods
    #========================================
    def get_stored_risk_scores(self, date: str) -> pd.DataFrame:
        # date = pd.to_datetime(date).date
        df = self.base_data.to_df()
        df = df.drop(columns=["trailing_days"])
        df = df[df["processed_on_date"] == date]

        if df.empty:
            raise BlackListValueError(f"date: {date} can not be found")

        df = df[["var_value", "processed_on_date", "var_trailing_payments", "var_trailing_fraud", "var_trailing_fraud_rate", "fraud_score"]]
        df["fraud_score"] = np.round(df["fraud_score"])
        df = df.rename(columns={
            "var_value":self.data.var_name,
            "processed_on_date": "Transaction Date",
            "var_trailing_payments": f"Number of Payments last {self.specs.lookback_days} days",
            "var_trailing_fraud": f"Number of Fraudulent Transactions last {self.specs.lookback_days} days",
            "var_trailing_fraud_rate": f"Fraud Rate last {self.specs.lookback_days} days",
            "fraud_score": "Fraud Score",
        })
        return df.sort_values(by=["Fraud Score"])


@dataclass(frozen=True)
class BlackListModelAll:
    in_params: dict[str, BlackListModel]

    @property
    def fraud_type(self) -> list[str]:
        return list(self.in_params.keys())

    def get(self, fraud_type: str) -> BlackListModel:

        if fraud_type not in self.in_params:
            raise BlackListValueError(f"fraud_type must be one of {self.fraud_type}")

        return self.in_params[fraud_type]
