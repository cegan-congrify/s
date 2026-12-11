"""Labels for the results plots, by the target they were made with (df.attrs["target"])."""

UNITS = {
    "number": {"unit": "Num", "axis": "Count prevented"},
    "value":  {"unit": "EUR", "axis": "EUR prevented"},
}


def labels_for(df) -> dict[str, str]:
    return UNITS[df.attrs.get("target", "number")]
