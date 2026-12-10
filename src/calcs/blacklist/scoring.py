from dataclasses import dataclass

import numpy as np
import pandas as pd
from duckdb import DuckDBPyRelation


@dataclass(frozen=True)
class Scorer:
    """Turns a fraud rate into a 0-100 score: 100 at rate 0, 50 at neutral_rate, 0 at rate 1."""

    neutral_rate: float

    def __post_init__(self):
        if not 0 < self.neutral_rate < 1:
            raise ValueError(f"neutral_rate must be strictly between 0 and 1, got {self.neutral_rate}")

    @classmethod
    def from_oot(cls, oot: DuckDBPyRelation) -> "Scorer":
        """Neutral rate = the mean trailing fraud rate over the Out-of-Time rows."""
        return cls(float(oot.to_df()["var_trailing_fraud_rate"].mean()))

    def score_sql(self, rate: str) -> str:
        """SQL expression scoring the column `rate`. The logistic form,
            100 / (1 + exp(-z)),  z = logit(neutral_rate) - logit(rate)
        rearranged to avoid the logs (DuckDB's ln(0) errors on var_values with no fraud):
            100 * (1 - r) * p / ((1 - r) * p + r * (1 - p))"""
        p = float(self.neutral_rate)
        return f"100 * (1 - {rate}) * {p!r} / ((1 - {rate}) * {p!r} + {rate} * {1 - p!r})"

    def score_relation(self, rel: DuckDBPyRelation, rate: str, out: str) -> DuckDBPyRelation:
        return rel.project(f"*, {self.score_sql(rate)} as {out}")

    def score_pd(self, rate: float | pd.Series) -> float | pd.Series:
        p = self.neutral_rate
        z = np.log(p / (1 - p)) - np.log(rate / (1 - rate))
        return 100 / (1 + np.exp(-z))
