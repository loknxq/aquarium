"""Shared validation for unit tests and every measurement API write."""

import math


KNOWN_PARAMETERS = frozenset({
    "temperature", "ph", "ammonia", "nitrites", "nitrates", "gh", "kh",
    "co2", "salinity", "calcium", "magnesium", "phosphates",
})


def validate_measurement_value(value: float, param_name: str) -> tuple[bool, str]:
    if param_name not in KNOWN_PARAMETERS:
        return False, "Неизвестный параметр измерения"
    if value is None:
        return False, "Значение не может быть пустым"
    if isinstance(value, bool):
        return False, "Значение должно быть числом"
    try:
        value = float(value)
    except (ValueError, TypeError, OverflowError):
        return False, "Значение должно быть числом"
    if not math.isfinite(value):
        return False, "Значение должно быть конечным числом"
    # Keep the existing maximum even though the column has more decimal places.
    if value > 99999999.99:
        return False, "Значение превышает допустимую точность хранения"
    if value < 0:
        suffix = " (допустимо 0-45°C)" if param_name == "temperature" else ""
        return False, "Значение не может быть отрицательным" + suffix
    if param_name == "temperature" and value > 45:
        return False, "Температура должна быть в диапазоне 0-45°C"
    if param_name == "ph" and value > 14:
        return False, "pH должен быть в диапазоне 0-14"
    if param_name in {"ammonia", "nitrites"} and value > 10:
        return False, f"{param_name} не может превышать 10 мг/л"
    if param_name == "nitrates" and value > 200:
        return False, "Нитраты не могут превышать 200 мг/л"
    if param_name in {"gh", "kh"} and value > 30:
        return False, f"{param_name} должен быть в диапазоне 0-30"
    if param_name == "salinity" and not 1.000 <= value <= 1.040:
        return False, "Соленость должна быть в диапазоне 1.000-1.040"
    if param_name == "calcium" and value > 600:
        return False, "Кальций должен быть в диапазоне 0-600 мг/л"
    return True, "OK"
