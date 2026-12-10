import yaml


class ConfigError(ValueError):
    pass


class classproperty:
    def __init__(self, func):
        self.func = func

    def __get__(self, instance, owner):
        return self.func(owner)


class Config:

    CONFIG_PATH = "src/config.yaml"
    __raw = None

    @classproperty
    def _raw(cls) -> dict:
        
        if cls.__raw is None:
            with open(cls.CONFIG_PATH) as f:
                cls.__raw = yaml.safe_load(f)
        
        return cls.__raw

    @classproperty
    def fraud_defintions(cls) -> dict:
        return cls._raw["fraud_defintions"]

    @classproperty
    def fraud_keys(cls) -> list[str]:
        return list(cls.fraud_defintions.keys())

    @classmethod
    def get_fraud_sql_criteria(cls, fraud_key: str) -> str:
        """
        A method to return the sql to extract the fraud labels
        Dont so the defintion of fraud can be stored in one place
        """
        if fraud_key not in cls.fraud_keys:
            raise ConfigError(f"Invalid fraud key: {fraud_key}. Must be one of {cls.fraud_defintions}")

        var = cls.fraud_defintions[fraud_key]["var"]
        values = cls.fraud_defintions[fraud_key]["values"]

        values_sql = ", ".join("'" + v.replace("\\", "\\\\").replace("'", "\\'") + "'" for v in values)

        return f"ifNull({var}, '') in ({values_sql})"
