"""Blocklist risk scoring for one variable (e.g. BIN) of one merchant.

Analysis / monthly training:
    data   = BlocklistData.from_merchant(merchant_id, var_name="bin")   # one ClickHouse query
    models = train(data)                                               # {fraud_type: BlockListModel}
    save_specs([m.spec for m in models.values()], "models/<merchant>/<yyyy-mm>.json")

Daily scoring:
    spec  = load_specs("models/<merchant>/<yyyy-mm>.json")["Chargeback Fraud"]
    model = BlockListModel.for_scoring(spec)                           # extracts the lookback window only
    model.risk_scores()
"""
from calcs.blocklist.dataset import BlocklistData
from calcs.blocklist.model import BlockListModel
from calcs.blocklist.spec import BlockListSpec, load_specs, save_specs
from calcs.blocklist.train import train, train_one

__all__ = ["BlocklistData", "BlockListModel", "BlockListSpec", "load_specs", "save_specs", "train", "train_one"]
