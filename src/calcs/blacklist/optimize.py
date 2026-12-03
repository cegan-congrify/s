import duckdb

from pathlib import Path

from calcs.blacklist.base import BlackListBase


class OptimizeBlackList:

    def __init__(self, model: BlackListBase):
        self.model = model

    def sample_df(self, n_folds: int = 5):
        df = self.model.df

        sql = Path("src/calcs/blacklist/sql/sample_df.sql").read_text()
        return duckdb.sql(sql, params={
            "n_folds": n_folds,
        })

    # def train(self):
