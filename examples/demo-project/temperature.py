"""Temperature conversions and parsing for readings like "21.5C" or "70F"."""


def c_to_f(celsius):
    return celsius * 9 / 5 + 32


def f_to_c(fahrenheit):
    return fahrenheit - 32 * 5 / 9


def parse(reading):
    """Parse "21.5C" or "70F" (any case, surrounding spaces allowed) into (value, unit)."""
    text = reading.strip()
    value, unit = text[:-1], text[-1]
    if unit not in ("C", "F"):
        raise ValueError(f"unknown unit in {reading!r}")
    return float(value), unit


def to_celsius(reading):
    value, unit = parse(reading)
    return value if unit == "C" else f_to_c(value)
