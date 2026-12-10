import copy
import duckdb
import logging
import pandas as pd
import numpy as np

from abc import ABC, abstractmethod
from pathlib import Path
from duckdb import ColumnExpression, ConstantExpression, DuckDBPyRelation
from typing import Iterable

from utils.clickhouse import get_clickhouse_client


logger = logging.getLogger(__name__)


class BlackListBaseError(ValueError):
    pass


class ScoringMacro:

    def __init__(self, neutral_probability: float):
        self.neutral_probability = neutral_probability
        self._neutral_log_odds = np.log(self.neutral_probability / (1-self.neutral_probability))
        # one macro per instance: models for different fraud types have different neutral rates
        self.macro_name = f"rate_to_score_{id(self)}"
        self._register_duckdb(self.macro_name)

    @classmethod
    def from_oot_data(cls, table: DuckDBPyRelation) -> "ScoringMacro":
        avg = table.to_df()["var_trailing_fraud_rate"].mean()
        return cls(avg)

    def rate_to_score_pd(self, rate: float | pd.Series) -> pd.Series:
        z = self._neutral_log_odds - np.log(rate / (1-rate))
        return 100 / (1 + np.exp(-z))

    def _register_duckdb(self, name: str = "rate_to_score", con=duckdb) -> None:
        """Registers `name(rate)` as a DuckDB macro, giving the same score as rate_to_score_pd.

        Rearranged to avoid the logs (DuckDB's ln(0) errors on BINs with no fraud):
            100 / (1 + exp(-z)) = 100 * (1 - r) * p / ((1 - r) * p + r * (1 - p))
        so rate 0 -> 100, rate 1 -> 0, rate = neutral_probability -> 50.
        """
        p = float(self.neutral_probability)
        con.sql(f"""
            create or replace macro {name}(rate) as
                100 * (1 - rate) * {p!r} / ((1 - rate) * {p!r} + rate * {1 - p!r})
        """)

    def rate_to_score_duck(self, table: DuckDBPyRelation, rate_name: str, out_name: str) -> DuckDBPyRelation:
        return table.project(f"*, {self.macro_name}({rate_name}) as {out_name}")



class BlackListDataExtractionBase(ABC):
    """Extracts and prepares the data for one variable (e.g. BIN). Use filter_fraud_type
    to get a copy restricted to a single fraud_type."""

    N_FOLDS = 5

    def __init__(self, merchant_id: str):
        self.merchant_id = merchant_id
        self.ch_client = get_clickhouse_client()

        # cached variables
        self._txn_df = None
        self._df = None
        self._fraud_type = None

    #========================================
    # Abstract Methods
    #========================================
    @abstractmethod
    def ext_df(self) -> DuckDBPyRelation:
        """
        Extracts a data frame from the Clickhouse database: one row per fraud_type, var_value,
        payment_date and dispute_date (the day the fraud became known; NULL for non-fraud),
        with num_payments and num_fraud.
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
    # Lazy Properties
    #========================================
    @property
    def txn_df(self) -> DuckDBPyRelation:
        """The ext_df extract, keeping the dispute dates (read by lookback_calcs.sql)."""

        if self._txn_df is None:
            self._txn_df = self.ext_df()

        return self._txn_df

    @property
    def df(self) -> DuckDBPyRelation:
        """One row per fraud_type, var_value and payment day, with the
        payments made that day and how many were ever found to be fraud."""

        if self._df is None:
            self._df = self.txn_df.aggregate(
                "fraud_type, var_value, payment_date::date as payment_date, "
                "sum(num_payments) as num_payments, sum(num_fraud) as num_fraud",
                "fraud_type, var_value, payment_date::date",
            )

        return self._df

    @property
    def fraud_type(self) -> list[str]:

        if self._fraud_type is None:
            rows = self.df.project("fraud_type").distinct().order("fraud_type").fetchall()
            self._fraud_type = [row[0] for row in rows]

        return self._fraud_type

    #========================================
    # Static Methods
    #========================================
    @staticmethod
    def black_list_df(txn_df: DuckDBPyRelation, trailing_days: int | Iterable[int], prior_strength: float = 0) -> DuckDBPyRelation:
        """Trailing payments, known fraud and fraud rate per var_value, day and trailing_days."""
        if isinstance(trailing_days, int):
            trailing_days = [trailing_days]

        sql = Path("src/calcs/blacklist/sql/lookback_calcs.sql").read_text()
        return duckdb.sql(sql, params={"trailing_days": list(trailing_days), "prior_strength": prior_strength})

    @staticmethod
    def filter_sample(df: DuckDBPyRelation, dim: str) -> DuckDBPyRelation:
        return df.filter(ColumnExpression("dimension") == ConstantExpression(dim)).project("* exclude (dimension)")

    #========================================
    # Data Methods
    #========================================
    def get_blacklist_df(self, trailing_days: int | Iterable[int], prior_strength: float = 0) -> DuckDBPyRelation:
        return self.black_list_df(self.txn_df, trailing_days, prior_strength)

    def get_sample_dim(self) -> DuckDBPyRelation:
        df = self.df  # read by sample_df.sql

        sql = Path("src/calcs/blacklist/sql/sample_df.sql").read_text()
        return duckdb.sql(sql, params={"n_folds": self.N_FOLDS})

    def estimate_prior_strength(self) -> dict[str, float | None]:
        """Empirical Bayes estimate of the shrinkage prior strength (alpha, in pseudo-payments)
        per fraud_type, from Train rows only. None where it's undefined (e.g. no fraud)."""
        df = self.get_sample_dim().filter("dimension = 'Train'")  # read by estimate_prior.sql

        sql = Path("src/calcs/blacklist/sql/estimate_prior.sql").read_text()
        rows = duckdb.sql(sql).fetchall()

        out = {}
        for fraud_type, p, k, n, rho, alpha in rows:
            logger.info("[%s] prior: merchant rate=%s  var_values=%d  payments=%d  rho=%s  alpha=%s",
                        fraud_type, p, k, n, rho, alpha)
            out[fraud_type] = alpha
        return out

    def sample(self, table_df: DuckDBPyRelation) -> tuple[DuckDBPyRelation, DuckDBPyRelation, DuckDBPyRelation]:
        """Splits table_df into Train / Validation / Out-of-Time samples by var_value-day."""
        sample_dim = self.get_sample_dim()

        # run the whole pipeline once and keep the result in memory
        duckdb.sql("""
            create or replace temp table full_sample as
            select t.*, s.dimension
            from table_df as t
            inner join sample_dim as s using (fraud_type, var_value, payment_date)
        """)
        full_df = duckdb.table("full_sample")

        train = self.filter_sample(full_df, "Train")
        test  = self.filter_sample(full_df, "Validation")
        oot   = self.filter_sample(full_df, "Out-of-Time")

        return train, test, oot

    def filter_fraud_type(self, fraud_type: str) -> "BlackListDataExtractionBase":
        """A copy of this extraction holding only fraud_type's rows (no new Clickhouse query)."""
        if fraud_type not in self.fraud_type:
            raise BlackListBaseError(f"fraud_type: {fraud_type} must be one of {self.fraud_type}")

        filtered = copy.copy(self)
        filtered._txn_df = self.txn_df.filter(ColumnExpression("fraud_type") == ConstantExpression(fraud_type))
        filtered._df = None  # rebuilt from the filtered txn_df
        filtered._fraud_type = [fraud_type]
        return filtered



class BlackListBase(ABC):
    """Trains a BlackListModel per fraud_type on the data from a BlackListDataExtractionBase."""

    DAY_STRESS = [3, 5, 7, 10, 14, 21, 28, 30, 45, 60, 90]
    PRIOR_STRENGTH = [0, 25, 50, 100, 200, 500, 1000]

    def __init__(self, data: BlackListDataExtractionBase):
        self._data = data

    #========================================
    # Properties
    #========================================
    @property
    def data(self) -> BlackListDataExtractionBase:
        return self._data

    #========================================
    # Static Methods
    #========================================
    @staticmethod
    def score_df(table_df: DuckDBPyRelation) -> DuckDBPyRelation:
        """The one-way blacklist's curve points: one per distinct block_score (see train.sql)."""
        sql = Path("src/calcs/blacklist/sql/train.sql").read_text()
        return duckdb.sql(sql)

    @staticmethod
    def curve_area_all_days(train: DuckDBPyRelation) -> dict[str, dict[int, float]]:
        """Area under the payment-level fraud-prevented (y) vs approvals-lost (x) curve of the
        one-way blacklist (see train.sql), per fraud_type and trailing_days, by the trapezoid rule
        from (0, 0). Covers every threshold, so it doesn't depend on picking one.
        Returns {fraud_type: {trailing_days: auc}}."""
        sql = Path("src/calcs/blacklist/sql/curve_area_all_days.sql").read_text()
        out: dict[str, dict[int, float]] = {}
        for fraud_type, days, auc in duckdb.sql(sql).fetchall():
            out.setdefault(fraud_type, {})[days] = auc
        return out

    @staticmethod
    def validate(df: DuckDBPyRelation, fraud_type: str, days: int) -> float | None:
        """AUC of one sample (Validation / Out-of-Time) for a single fraud_type and lookback."""
        scored = BlackListBase.score_df(
            df.filter(
                (ColumnExpression("fraud_type") == ConstantExpression(fraud_type))
                & (ColumnExpression("trailing_days") == ConstantExpression(days))
            )
        )
        return BlackListBase.curve_area_all_days(scored).get(fraud_type, {}).get(days)

    #========================================
    # Training Methods
    #========================================
    def train_type(self, fraud_type: str) -> "BlackListModel" | None:
        from calcs.blacklist.model import BlackListModel, ModelSpec

        """Picks the best lookback for one fraud_type. Returns None if no lookback has a valid AUC."""
        data = self.data.filter_fraud_type(fraud_type)

        # Estimate the Prior
        prior = data.estimate_prior_strength()[fraud_type]

        abt = data.get_blacklist_df(self.DAY_STRESS, prior)
        train, test, oot = data.sample(abt)

        scores = self.curve_area_all_days(self.score_df(train)).get(fraud_type, {})
        scores = {d: a for d, a in scores.items() if a is not None}
        for days, auc in scores.items():
            logger.info("[%s] trailing_days=%3d  auc=%.4f", fraud_type, days, auc)

        if not scores:
            logger.warning("[%s] no valid AUC, skipping", fraud_type)
            return None

        lb_days = max(scores, key=scores.get)
        test_score = self.validate(test, fraud_type, lb_days)
        oot_score  = self.validate(oot, fraud_type, lb_days)

        fmt = lambda a: "n/a" if a is None else f"{a:.4f}"
        logger.info("[%s] best trailing_days=%d  train auc=%.4f  validation auc=%s  oot auc=%s",
                    fraud_type, lb_days, scores[lb_days], fmt(test_score), fmt(oot_score))

        data_class = ModelSpec(
            extractor_cls=type(self.data),
            merchant_id=data.merchant_id,
            lookback_days=lb_days,
            scoring=ScoringMacro.from_oot_data(oot),
            fraud_type=fraud_type,
            prior=prior,
        )

        return BlackListModel(data_class)

    def train(self) -> "BlackListModelAll":
        from calcs.blacklist.model import BlackListModelAll

        """Trains every fraud_type separately. Fraud types with no valid AUC are left out."""
        logger.info("Training lookback over trailing_days=%s", self.DAY_STRESS)

        models = {}
        for fraud_type in self.data.fraud_type:
            model = self.train_type(fraud_type)
            if model is not None:
                models[fraud_type] = model

        return BlackListModelAll(models)
