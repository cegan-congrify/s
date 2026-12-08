import duckdb
import importlib
import json
import pandas as pd
import numpy as np

from pathlib import Path
from duckdb import DuckDBPyRelation
from typing import Iterable, TYPE_CHECKING
from pyarrow import Table
from dataclasses import dataclass

if TYPE_CHECKING:  # base.py imports this module, so only import it for type hints
    from calcs.blacklist.base import BlackListDataExtractionBase


# Results classes
from calcs.blacklist.results.BlacklistFraudScoreThresholdStress import BlacklistFraudScoreThresholdStress
from calcs.blacklist.results.BlacklistFraudRateThresholdStress import BlacklistFraudRateThresholdStress
from calcs.blacklist.results.BlackListTimeSeries import BlackListTimeSeries



class BlackListValueError(ValueError):
    pass


class ScoringMacro:

    def __init__(self, neutral_probability: float):
        self.neutral_probability = neutral_probability
        self._neutral_log_odds = np.log(self.neutral_probability / (1-self.neutral_probability))
        # one macro per instance: models for different fraud types have different neutral rates
        self.macro_name = f"rate_to_score_{id(self)}"
        self._register_duckdb(self.macro_name)

    @classmethod
    def from_oot_data(cls, table: Table) -> "ScoringMacro":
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




class BlackListModel:
    """A trained blacklist for one fraud_type: the data it runs on, its lookback and its scoring."""

    def __init__(self, data: "BlackListDataExtractionBase", lookback_days: int, scoring: ScoringMacro):
        self._data = data
        self._lookback_days = lookback_days
        self._scoring = scoring

        # 30 days of validation unless updated
        self.validation_days = 30
        self._base_data = None

    #========================================
    # Constructing
    #========================================
    @classmethod
    def from_neutral_probability(cls, data: "BlackListDataExtractionBase", lookback_days: int, neutral_probability: float) -> "BlackListModel":
        scoring = ScoringMacro(neutral_probability)
        return cls(data, lookback_days, scoring)

    #========================================
    # Saving / Loading
    #========================================
    def to_dict(self) -> dict:
        """The trained parameters only: no data, no database connection."""
        data_cls = type(self.data)
        return {
            "data_class": f"{data_cls.__module__}:{data_cls.__qualname__}",
            "merchant_id": self.data.merchant_id,
            "fraud_type": self.fraud_type,
            "lookback_days": int(self.lookback_days),
            "neutral_probability": float(self.scoring.neutral_probability),
        }

    @classmethod
    def from_dict(cls, params: dict) -> "BlackListModel":
        """Rebuilds the model from to_dict's output. The data is extracted from the database
        again (lazily, on first use), so the analysis runs on current data."""
        module_name, class_name = params["data_class"].split(":")
        data_cls = getattr(importlib.import_module(module_name), class_name)
        data = data_cls(params["merchant_id"]).filter_fraud_type(params["fraud_type"])
        return cls.from_neutral_probability(data, params["lookback_days"], params["neutral_probability"])

    def save(self, path: str | Path) -> None:
        Path(path).write_text(json.dumps(self.to_dict(), indent=2))

    @classmethod
    def load(cls, path: str | Path) -> "BlackListModel":
        return cls.from_dict(json.loads(Path(path).read_text()))

    #========================================
    # Static Properties
    #========================================
    @property
    def data(self) -> "BlackListDataExtractionBase":
        return self._data

    @property
    def fraud_type(self) -> str:
        fraud_types = self.data.fraud_type
        if len(fraud_types) != 1:
            raise BlackListValueError(f"model data must hold one fraud_type, found {fraud_types}")
        return fraud_types[0]

    @property
    def lookback_days(self) -> int:
        return self._lookback_days

    @property
    def var_name(self) -> str:
        return self.data.var_name

    @property
    def scoring(self) -> ScoringMacro:
        return self._scoring

    #========================================
    # Lazy Properties
    #========================================
    @property
    def base_data(self) -> DuckDBPyRelation:

        if self._base_data is None:
            df = self.data.get_blacklist_df(self.lookback_days)
            self._base_data = self.scoring.rate_to_score_duck(df, "var_trailing_fraud_rate", "fraud_score")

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
        df = df[["var_value", "processed_on_date", "var_trailing_payments", "var_trailing_fraud", "var_trailing_fraud_rate", "fraud_score"]]
        df["fraud_score"] = np.round(df["fraud_score"])
        df = df.rename(columns={
            "var_value":self.var_name,
            "processed_on_date": "Transaction Date",
            "var_trailing_payments": f"Number of Payments last {self.lookback_days} days",
            "var_trailing_fraud": f"Number of Fraudulent Transactions last {self.lookback_days} days",
            "var_trailing_fraud_rate": f"Fraud Rate last {self.lookback_days} days",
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

    def save(self, path: str | Path) -> None:
        params = [model.to_dict() for model in self.in_params.values()]
        Path(path).write_text(json.dumps(params, indent=2))

    @classmethod
    def load(cls, path: str | Path) -> "BlackListModelAll":
        """Rebuilds every model. Models from the same extraction share one database query."""
        extractions = {}
        models = {}
        for params in json.loads(Path(path).read_text()):
            key = (params["data_class"], params["merchant_id"])
            if key not in extractions:
                module_name, class_name = params["data_class"].split(":")
                data_cls = getattr(importlib.import_module(module_name), class_name)
                extractions[key] = data_cls(params["merchant_id"])

            data = extractions[key].filter_fraud_type(params["fraud_type"])
            models[params["fraud_type"]] = BlackListModel.from_neutral_probability(
                data, params["lookback_days"], params["neutral_probability"]
            )
        return cls(models)
