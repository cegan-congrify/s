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
    def fraud_parameters(cls) -> dict:
        """The fraud definitions as ClickHouse query parameters: for each fraud key,
        {<key>_var:Identifier} (the column) and {<key>_values:Array(String)} (the values)."""
        params = {}
        for key, d in cls.fraud_defintions.items():
            params[f"{key}_var"] = d["var"]
            params[f"{key}_values"] = list(d["values"])
        return params
