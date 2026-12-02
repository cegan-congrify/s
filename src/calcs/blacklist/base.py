import duckdb
import pandas as pd

from abc import ABC, abstractmethod
from pyarrow.lib import Table
from pathlib import Path
from duckdb import DuckDBPyRelation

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

    @property
    def df(self) -> Table:

        if self._df is None:
            self._df = self.ext_df()
        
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
    def _apply_black_list(black_list_df, fraud_rate_threshold: float, n_payments_lower_bound: int = 0) -> DuckDBPyRelation:
        """
        """
        if fraud_rate_threshold < 0 or fraud_rate_threshold > 1:
            raise BlackListValueError("fraud_rate_threshold must be between 0 and 1")

        sql = Path("src/calcs/blacklist/sql/apply_blacklist.sql").read_text()
        return duckdb.sql(sql, params={
            "fraud_rate_threshold": fraud_rate_threshold,
            "n_payments_lower_bound": n_payments_lower_bound
        })

    @staticmethod
    def _apply_black_list_to_df(black_list_df, fraud_rate_threshold: float, n_payments_lower_bound: int = 0) -> pd.DataFrame:
        """
        """
        return BlackListBase._apply_black_list(black_list_df, fraud_rate_threshold, n_payments_lower_bound).df()

    @staticmethod
    def _agg_blacklist(df: pd.DataFrame, groupby_col: str) -> pd.DataFrame:
        sum_cols = [
            "num_payments", "num_hard_fraud",
            "num_payments_post_block", "num_hard_fraud_post_block",
            "num_hard_fraud_prevented", "num_payments_prevented",
        ]
        df = df.groupby(groupby_col, as_index=False)[sum_cols].sum()

        #calculating the fraud rates
        df["hard_fraud_rate"] = df["num_hard_fraud"] / df["num_payments"]
        df["hard_fraud_rate_post_block"] = df["num_hard_fraud_post_block"] / df["num_payments_post_block"]

        out = df[[groupby_col, "hard_fraud_rate", "hard_fraud_rate_post_block", "num_hard_fraud_prevented", "num_payments_prevented"]]
        return out

    def blacklist_time_series(self, trailing_days: int, fraud_rate_threshold: int, n_payments_lower_bound: int = 0) -> pd.DataFrame:
        """
        """
        black_list_df = self._black_list_df(trailing_days)
        table_df = BlackListBase._apply_black_list_to_df(black_list_df, fraud_rate_threshold, n_payments_lower_bound)
        out_df = BlackListBase._agg_blacklist(table_df, "processed_on_date")
        return BlackListTimeSeries(out_df)

    def fraud_rate_threshold_stress(self, trailing_days: int, fraud_rate_thresholds: list[float] = None, n_payments_lower_bound: int = 0) -> pd.DataFrame:
        """
        """
        if fraud_rate_thresholds is None:
            fraud_rate_thresholds = [0.1, 0.2, 0.3, 0.4, 0.5, 0.6, 0.7, 0.8, 0.9]

        out = []
        for fraud_rate_threshold in fraud_rate_thresholds:
            black_list_df = self._black_list_df(trailing_days)
            table_df = BlackListBase._apply_black_list_to_df(black_list_df, fraud_rate_threshold, n_payments_lower_bound)
            out.append(table_df)

        df = pd.concat(out, ignore_index=True)
        agg_df = BlackListBase._agg_blacklist(df, "fraud_rate_threshold")

        return BlacklistFraudRateThresholdStress(agg_df)

    def trailing_days_stress(self, trailing_days_max: int, fraud_rate_threshold: float, n_payments_lower_bound: int = 0) -> pd.DataFrame:
        """
        """
        out = []
        for trailing_days in range(1, trailing_days_max + 1):
            black_list_df = self._black_list_df(trailing_days)
            table_df = BlackListBase._apply_black_list_to_df(black_list_df, fraud_rate_threshold, n_payments_lower_bound)
            out.append(table_df)

        df = pd.concat(out, ignore_index=True)
        agg_df = BlackListBase._agg_blacklist(df, "trailing_days")

        return BlacklistFraudRateTrailingDaysStress(agg_df)
