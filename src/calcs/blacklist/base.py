import duckdb
import pandas as pd

from abc import ABC, abstractmethod
from pyarrow.lib import Table
from pathlib import Path
from duckdb import DuckDBPyRelation
from typing import Iterable

from utils.clickhouse import get_clickhouse_client

# Results classes
from calcs.blacklist.results.BlacklistFraudRateTrailingDaysStress import BlacklistFraudRateTrailingDaysStress
from calcs.blacklist.results.BlacklistFraudRateThresholdStress import BlacklistFraudRateThresholdStress
from calcs.blacklist.results.BlackListTimeSeries import BlackListTimeSeries



class BlackListValueError(ValueError):
    pass



class BlackListBase(ABC):

    def __init__(self, merchant_id: str):
        self.merchant_id = merchant_id

        self.ch_client = get_clickhouse_client()
        self._df = None
        self.start_date = None

    @abstractmethod
    def ext_df(self) -> Table:
        """
        Extracts a data frame from the CLickhouse database.
        """
        pass

    @property
    @abstractmethod
    def var_name(self) -> str:
        """
        the varname as it appears on clickhouse
        """
        pass

    REQUIRED_COLUMNS = ("var_value", "processed_on_date", "num_payments", "num_fraud")

    @staticmethod
    def validate_df(df: Table) -> None:

        missing = [c for c in BlackListBase.REQUIRED_COLUMNS if c not in df.column_names]
        if missing:
            raise BlackListValueError(f"df from Clickhouse extraction is missing columns: {missing}")

    @property
    def df(self) -> Table:

        if self._df is None:
            self._df = self.ext_df()
            BlackListBase.validate_df(self._df)

        return self._df

    def _black_list_df(self, trailing_days: int) -> DuckDBPyRelation:
        """
        """
        df = self.df
        sql = Path("src/calcs/blacklist/sql/fraud_rate_escalation.sql").read_text()
        
        out = duckdb.sql(sql, params={"trailing_days": trailing_days})

        if self.start_date is not None:
            out = out.filter(f"processed_on_date >= '{self.start_date}'")

        return out
    
    def set_start_date(self, start_date: str) -> None:
        """
        Sets the start date for the data frame.
        """
        self.start_date = start_date

    @staticmethod
    def _apply_black_list(black_list_df, fraud_rate_thresholds: float | list[float], n_payments_lower_bound: int = 0) -> DuckDBPyRelation:
        """
        Applies one or more fraud rate thresholds in a single query.
        """
        if isinstance(fraud_rate_thresholds, (int, float)):
            fraud_rate_thresholds = [fraud_rate_thresholds]
        fraud_rate_thresholds = [float(t) for t in fraud_rate_thresholds]

        if any(t < 0 or t > 1 for t in fraud_rate_thresholds):
            raise BlackListValueError("fraud_rate_threshold must be between 0 and 1")

        sql = Path("src/calcs/blacklist/sql/apply_blacklist.sql").read_text()
        return duckdb.sql(sql, params={
            "fraud_rate_thresholds": fraud_rate_thresholds,
            "n_payments_lower_bound": n_payments_lower_bound
        })

    @staticmethod
    def _apply_black_list_to_df(black_list_df, fraud_rate_thresholds: float | list[float], n_payments_lower_bound: int = 0) -> pd.DataFrame:
        """
        """
        return BlackListBase._apply_black_list(black_list_df, fraud_rate_thresholds, n_payments_lower_bound).df()

    @staticmethod
    def _agg_blacklist(df: pd.DataFrame, groupby_col: str) -> pd.DataFrame:
        sum_cols = [
            "num_payments", "num_fraud",
            "num_payments_post_block", "num_fraud_post_block",
            "num_fraud_prevented", "num_approved_payments_prevented",
        ]
        df = df.groupby(groupby_col, as_index=False)[sum_cols].sum()

        #calculating the fraud rates
        df["fraud_rate"] = df["num_fraud"] / df["num_payments"]
        df["fraud_rate_post_block"] = df["num_fraud_post_block"] / df["num_payments_post_block"]

        out = df[[groupby_col, "fraud_rate", "fraud_rate_post_block", "num_fraud_prevented", "num_approved_payments_prevented"]]
        return out

    def blacklist_time_series(self, trailing_days: int, fraud_rate_threshold: float, n_payments_lower_bound: int = 0) -> pd.DataFrame:
        """
        """
        black_list_df = self._black_list_df([trailing_days])
        table_df = BlackListBase._apply_black_list_to_df(black_list_df, fraud_rate_threshold, n_payments_lower_bound)
        out_df = BlackListBase._agg_blacklist(table_df, "processed_on_date")
        return BlackListTimeSeries(out_df)

    def fraud_rate_threshold_stress(self, trailing_days: int, fraud_rate_thresholds: list[float] = None, n_payments_lower_bound: int = 0) -> pd.DataFrame:
        """
        """
        if fraud_rate_thresholds is None:
            fraud_rate_thresholds = [0.1, 0.2, 0.3, 0.4, 0.5, 0.6, 0.7, 0.8, 0.9]

        black_list_df = self._black_list_df([trailing_days])
        table_df = BlackListBase._apply_black_list_to_df(black_list_df, fraud_rate_thresholds, n_payments_lower_bound)
        agg_df = BlackListBase._agg_blacklist(table_df, "fraud_rate_threshold")

        return BlacklistFraudRateThresholdStress(agg_df)

    def trailing_days_stress(self, trailing_days_max: int, fraud_rate_threshold: float, n_payments_lower_bound: int = 0) -> pd.DataFrame:
        """
        """
        black_list_df = self._black_list_df(list(range(1, trailing_days_max + 1)))
        table_df = BlackListBase._apply_black_list_to_df(black_list_df, fraud_rate_threshold, n_payments_lower_bound)

        agg_df = BlackListBase._agg_blacklist(table_df, "trailing_days")

        return BlacklistFraudRateTrailingDaysStress(agg_df)

    #==================================
    # Optimization Classes
    #==================================
    def optimization_class(self) -> "OptimizeBlackList":
        from calcs.blacklist.optimize import OptimizeBlackList
        return OptimizeBlackList(self)
