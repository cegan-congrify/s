"""Picks each fraud_type's lookback and prior, and records them in a BlockListSpec."""
import logging
from datetime import date

from duckdb import ColumnExpression, ConstantExpression, DuckDBPyRelation

from calcs.blocklist.dataset import BlocklistData
from calcs.blocklist.model import BlockListModel, BlockListModels
from calcs.blocklist.scoring import Scorer
from calcs.blocklist.spec import BlockListSpec
from calcs.blocklist.sql_runner import run_sql


logger = logging.getLogger(__name__)

DAY_STRESS = [3, 5, 7, 10, 14, 21, 28, 30, 45, 60, 90]


#========================================
# Curve and AUC
#========================================
def curve_points(table_df: DuckDBPyRelation) -> DuckDBPyRelation:
    """The one-way blocklist's curve points: one per distinct block_score (see train.sql)."""
    return run_sql("train.sql", table_df=table_df)


def curve_area(table_df: DuckDBPyRelation) -> dict[str, dict[int, float]]:
    """Area under the payment-level fraud-prevented (y) vs approvals-lost (x) curve of the
    one-way blocklist (see train.sql), per fraud_type and trailing_days, by the trapezoid rule
    from (0, 0). Covers every threshold, so it doesn't depend on picking one.
    Returns {fraud_type: {trailing_days: auc}}."""
    out: dict[str, dict[int, float]] = {}
    for fraud_type, days, auc in run_sql("curve_area_all_days.sql", train=curve_points(table_df)).fetchall():
        out.setdefault(fraud_type, {})[days] = auc
    return out


def sample_auc(sample: DuckDBPyRelation, fraud_type: str, days: int) -> float | None:
    """AUC of one sample (Validation / Out-of-Time) for a single fraud_type and lookback."""
    rows = sample.filter(
        (ColumnExpression("fraud_type") == ConstantExpression(fraud_type))
        & (ColumnExpression("trailing_days") == ConstantExpression(days))
    )
    return curve_area(rows).get(fraud_type, {}).get(days)


#========================================
# Training
#========================================
def train_one(data: BlocklistData, fraud_type: str, lookbacks: list[int] = DAY_STRESS) -> BlockListModel | None:
    """Picks the best lookback for one fraud_type. Returns None if it can't be trained
    (no prior, no valid AUC, or no fraud in the Out-of-Time sample to set the score's scale)."""
    data = data.for_fraud_type(fraud_type)

    prior = data.estimate_prior()[fraud_type]
    if prior is None:
        logger.warning("[%s] prior is undefined (no fraud, or a single %s), skipping", fraud_type, data.var_name)
        return None

    abt = data.trailing_rates(lookbacks, prior)
    train, validation, oot = data.sample(abt)

    scores = curve_area(train).get(fraud_type, {})
    scores = {d: a for d, a in scores.items() if a is not None}
    for days, auc in scores.items():
        logger.info("[%s] trailing_days=%3d  auc=%.4f", fraud_type, days, auc)

    if not scores:
        logger.warning("[%s] no valid AUC, skipping", fraud_type)
        return None

    lb_days = max(scores, key=scores.get)
    validation_auc = sample_auc(validation, fraud_type, lb_days)
    oot_auc = sample_auc(oot, fraud_type, lb_days)

    fmt = lambda a: "n/a" if a is None else f"{a:.4f}"
    logger.info("[%s] best trailing_days=%d  train auc=%.4f  validation auc=%s  oot auc=%s",
                fraud_type, lb_days, scores[lb_days], fmt(validation_auc), fmt(oot_auc))

    try:
        scorer = Scorer.from_oot(oot)
    except ValueError as e:
        logger.warning("[%s] can't set the score's scale from the Out-of-Time sample (%s), skipping", fraud_type, e)
        return None

    spec = BlockListSpec(
        merchant_id=data.merchant_id,
        var_name=data.var_name,
        fraud_type=fraud_type,
        lookback_days=lb_days,
        prior=prior,
        neutral_rate=scorer.neutral_rate,
        trained_on=date.today(),
        data_until=data.last_date,
        target=data.target,
        train_auc=scores[lb_days],
        validation_auc=validation_auc,
        oot_auc=oot_auc,
    )
    return BlockListModel(spec, data)


def train(data: BlocklistData, lookbacks: list[int] = DAY_STRESS) -> dict[str, BlockListModel]:
    """Trains every fraud_type separately, on the one extract. Fraud types that can't be
    trained are left out. Save the result with save_specs([m.spec for m in models.values()], path)."""
    logger.info("Training lookback over trailing_days=%s", lookbacks)

    models = {}
    for fraud_type in data.fraud_types:
        model = train_one(data, fraud_type, lookbacks)
        if model is not None:
            models[fraud_type] = model

    return BlockListModels(models)
