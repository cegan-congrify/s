"""Blacklist risk scoring for one variable (e.g. BIN) of one merchant.

Analysis / monthly training:
    data   = BlacklistData.from_merchant(merchant_id, var_name="bin")   # one ClickHouse query
    models = train(data)                                               # {fraud_type: BlackListModel}
    save_specs([m.spec for m in models.values()], "models/<merchant>/<yyyy-mm>.json")

Daily scoring:
    spec  = load_specs("models/<merchant>/<yyyy-mm>.json")["Chargeback Fraud"]
    model = BlackListModel.for_scoring(spec)                           # extracts the lookback window only
    model.risk_scores()
"""
from calcs.blacklist.dataset import BlacklistData
from calcs.blacklist.model import BlackListModel
from calcs.blacklist.spec import BlackListSpec, load_specs, save_specs
from calcs.blacklist.train import train, train_one

__all__ = ["BlacklistData", "BlackListModel", "BlackListSpec", "load_specs", "save_specs", "train", "train_one"]
