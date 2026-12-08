import duckdb
import logging

from abc import ABC, abstractmethod
from pathlib import Path
from duckdb import DuckDBPyRelation
from typing import Iterable

from utils.clickhouse import get_clickhouse_client
from calcs.blacklist.model import BlackListModel, BlackListModelAll, ScoringMacro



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
    def curve_area_all_days(train: DuckDBPyRelation) -> dict[str, dict[int, float]]:
        """Area under the fraud-prevented (y) vs approvals-lost (x) curve, per fraud_type and
        trailing_days, by the trapezoid rule starting from (0, 0). Groups with an undefined rate
        (0/0) give NULL. Returns {fraud_type: {trailing_days: auc}}."""
        sql = Path("src/calcs/blacklist/sql/curve_area_all_days.sql").read_text()
        out: dict[str, dict[int, float]] = {}
        for fraud_type, days, auc in duckdb.sql(sql).fetchall():
            out.setdefault(fraud_type, {})[days] = auc
        return out

    @staticmethod
    def filter_and_validate(df: DuckDBPyRelation, fraud_type: str, days: int) -> float:
        """Scores one sample (Validation / Out-of-Time) for a single fraud_type and lookback."""
        scored = BlackListBase.score_df(
            df.filter(f"fraud_type = '{fraud_type}' and trailing_days = {days}")
        )
        return BlackListBase.curve_area_all_days(scored).get(fraud_type, {}).get(days)

    @staticmethod
    def black_list_df(df: DuckDBPyRelation , trailing_days: int | Iterable[int]) -> DuckDBPyRelation:
        """
        """
        if isinstance(trailing_days, int):
            trailing_days = [trailing_days]

        sql = Path("src/calcs/blacklist/sql/lookback_calcs.sql").read_text()      
        out = duckdb.sql(sql, params={"trailing_days": trailing_days})
        return out
        
    #========================================
    # Hidden Methods
    #========================================
    def _black_list_df(self, trailing_days: Iterable[int]) -> DuckDBPyRelation:
        """
        """
        return BlackListBase.black_list_df(self.df, trailing_days)

    def _create_output_class(self, data: DuckDBPyRelation, lookback_days: int):
        scoring = ScoringMacro.from_oot_data(data)
        return BlackListModel(
            lookback_days=lookback_days,
            var_name=self.var_name,
            ext_df=self.ext_df,
            scoring=scoring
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
    def train(self) -> dict[str, BlackListModel]:
        """Picks the best lookback for each fraud_type separately.
        Returns {fraud_type: BlackListModel}."""

        logger.info("Training lookback over trailing_days=%s", self.DAY_STRESS)

        abt = self._black_list_df(self.DAY_STRESS)
        train, test, oot = self.sample(abt, 5)

        train_days = BlackListBase.score_df(train)
        all_scores = BlackListBase.curve_area_all_days(train_days)

        models = {}
        for fraud_type, scores in all_scores.items():
            scores = {d: a for d, a in scores.items() if a is not None}
            for days, auc in scores.items():
                logger.info("[%s] trailing_days=%3d  auc=%.4f", fraud_type, days, auc)

            if not scores:
                logger.warning("[%s] no valid AUC, skipping", fraud_type)
                continue

            lb_days = max(scores, key=scores.get)
            test_score = BlackListBase.filter_and_validate(test, fraud_type, lb_days)
            oot_score  = BlackListBase.filter_and_validate(oot, fraud_type, lb_days)

            fmt = lambda a: "n/a" if a is None else f"{a:.4f}"
            logger.info("[%s] best trailing_days=%d  train auc=%.4f  validation auc=%s  oot auc=%s",
                        fraud_type, lb_days, scores[lb_days], fmt(test_score), fmt(oot_score))

            models[fraud_type] = self._create_output_class(oot, lb_days)

        return BlackListModelAll(models)
