"""A trained blacklist's settings: small, saved as JSON, no data and no connections.
Train monthly and save the specs; score daily by loading one and handing it fresh data."""
import json
from dataclasses import asdict, dataclass, fields
from datetime import date
from pathlib import Path
from typing import Iterable

from calcs.blacklist.scoring import Scorer


SPEC_VERSION = 1


@dataclass(frozen=True)
class BlackListSpec:
    merchant_id: str
    var_name: str               # the column assessed, e.g. "bin"
    fraud_type: str
    lookback_days: int
    prior: float                # shrinkage strength, in pseudo-payments
    neutral_rate: float         # the fraud rate that scores 50
    trained_on: date            # when training ran
    data_until: date            # the last payment date in the training data
    target: str = "number"      # "number" or "value" (see BlacklistData.TARGETS); old specs: "number"
    train_auc: float | None = None
    validation_auc: float | None = None
    oot_auc: float | None = None

    @property
    def scorer(self) -> Scorer:
        return Scorer(self.neutral_rate)

    def to_dict(self) -> dict:
        out = asdict(self)
        out["trained_on"] = self.trained_on.isoformat()
        out["data_until"] = self.data_until.isoformat()
        return {"spec_version": SPEC_VERSION, **out}

    @classmethod
    def from_dict(cls, d: dict) -> "BlackListSpec":
        version = d.get("spec_version")
        if version != SPEC_VERSION:
            raise ValueError(f"spec_version {version} isn't supported (expected {SPEC_VERSION})")
        known = {f.name for f in fields(cls)}
        kwargs = {k: v for k, v in d.items() if k in known}
        kwargs["trained_on"] = date.fromisoformat(kwargs["trained_on"])
        kwargs["data_until"] = date.fromisoformat(kwargs["data_until"])
        return cls(**kwargs)


def save_specs(specs: Iterable[BlackListSpec], path: str | Path) -> None:
    """Saves one training run's specs (one per fraud_type) to a JSON file."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps([s.to_dict() for s in specs], indent=2))


def load_specs(path: str | Path) -> dict[str, BlackListSpec]:
    """Loads a file written by save_specs, keyed by fraud_type."""
    specs = [BlackListSpec.from_dict(d) for d in json.loads(Path(path).read_text())]
    return {s.fraud_type: s for s in specs}
