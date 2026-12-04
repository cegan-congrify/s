import duckdb
import logging

from abc import ABC, abstractmethod
from pathlib import Path
from duckdb import DuckDBPyRelation
from typing import Iterable

from utils.clickhouse import get_clickhouse_client
from calcs.blacklist.model import BlackListModel



logger = logging.getLogger(__name__)




class BlackListBase(ABC):

    DAY_STRESS = [3, 5, 7, 10, 14, 21, 28, 30, 45, 60, 90]

    def __init__(self, merchant_id: str):
        self.merchant_id = merchant_id
        self.ch_client = get_clickhouse_client()

        #cached variables
        self._df = None

    #========================================
    # Abstract Methods
    #========================================
    @abstractmethod
    def ext_df(self) -> DuckDBPyRelation:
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

    #========================================
    # Properties
    #========================================
    @property
    def df(self) -> DuckDBPyRelation:
        
        if self._df is None:
            self._df = self.ext_df()

        return self._df

    #========================================
    # Static Methods
    #========================================
    @staticmethod
    def filter_sample(df: DuckDBPyRelation, dim: str) -> DuckDBPyRelation:
        return df.filter(f"dimension = '{dim}'").project("* exclude (dimension)")

    @staticmethod
    def score_df(table_df: DuckDBPyRelation) -> DuckDBPyRelation:
        sql = Path("src/calcs/blacklist/sql/train.sql").read_text()
        return duckdb.sql(sql)

    @staticmethod
    def curve_area_all_days(train: DuckDBPyRelation) -> dict[int: float]:
        """Area under the fraud-prevented (y) vs approvals-lost (x) curve, one per group_by group,
        by the trapezoid rule starting from (0, 0). Groups with an undefined rate (0/0) give NULL."""
        sql = Path("src/calcs/blacklist/sql/curve_area_all_days.sql").read_text()
        return duckdb.sql(sql).to_df().set_index("trailing_days")["auc"].to_dict()

    @staticmethod
    def filter_and_validate(df: DuckDBPyRelation, days: int) -> float:
        """Scores one sample (Validation / Out-of-Time) for a single lookback."""
        scored = BlackListBase.score_df(df.filter(f"trailing_days = {days}"))
        return BlackListBase.curve_area_all_days(scored)[days]

    #========================================
    # Hidden Methods
    #========================================
    def _black_list_df(self, trailing_days: Iterable[int]) -> DuckDBPyRelation:
        """
        """
        df = self.df
        sql = Path("src/calcs/blacklist/sql/lookback_calcs.sql").read_text()      
        out = duckdb.sql(sql, params={"trailing_days": trailing_days})
        return out

    def _create_output_class(self, data: DuckDBPyRelation, lookback_days: int):
        base_data = data.filter(f"trailing_days = {lookback_days} and has_full_window").select(f"""
            var_value,
            processed_on_date,
            trailing_days,
            var_payments   as num_payments,
            var_fraud      as num_fraud,
            var_fraud_rate as fraud_rate
        """)
        return BlackListModel(
            base_data=duckdb.from_arrow(base_data),
            lookback_days=lookback_days,
            var_name=self.var_name
        )
        
    #========================================
    # Sampling Methods
    #========================================
    def get_sample_dim(self, n_folds: int = 5):
        df = self.df

        sql = Path("src/calcs/blacklist/sql/sample_df.sql").read_text()
        return duckdb.sql(sql, params={
            "n_folds": n_folds,
        })

    def sample(self, table_df: DuckDBPyRelation, n_folds: int = 5) -> tuple[DuckDBPyRelation, DuckDBPyRelation, DuckDBPyRelation]:
        """Adds the Train / Validation / Out-of-Time label to each BIN-day."""
        sample_dim = self.get_sample_dim(n_folds)

        # run the whole pipeline once and keep the result in memory
        duckdb.sql("""
            create or replace temp table full_sample as
            select t.*, s.dimension
            from table_df as t
            inner join sample_dim as s using (var_value, processed_on_date)
        """)
        full_df = duckdb.table("full_sample")

        train = BlackListBase.filter_sample(full_df, "Train")
        test  = BlackListBase.filter_sample(full_df, "Validation")
        oot   = BlackListBase.filter_sample(full_df, "Out-of-Time")

        return train, test, oot

    #========================================
    # Training Methods
    #========================================
    def train(self):

        logger.info("Training lookback over trailing_days=%s", self.DAY_STRESS)

        abt = self._black_list_df(self.DAY_STRESS)
        train, test, oot = self.sample(abt, 5)

        train_days = BlackListBase.score_df(train)

        scores = BlackListBase.curve_area_all_days(train_days)
        for days, auc in scores.items():
            logger.info("trailing_days=%3d  auc=%.4f", days, auc)

        lb_days = max(scores, key=scores.get)
        logger.info("Best trailing_days=%d (auc=%.4f)", lb_days, scores[lb_days])

        test_score = BlackListBase.filter_and_validate(test, lb_days)
        oot_score  = BlackListBase.filter_and_validate(oot, lb_days)

        logger.info("trailing_days=%d  train auc=%.4f  validation auc=%.4f  oot auc=%.4f",
                    lb_days, scores[lb_days], test_score, oot_score)

        return self._create_output_class(oot, lb_days)
