"""Exact resource and measurement numbers at the JSON and ledger boundaries."""
from decimal import Decimal, InvalidOperation, localcontext
from fractions import Fraction
import json
import math
import sys


_COUNTS = {"gpus", "max_gpus", "max_workers", "max_calls"}
_HOURS = {"hours", "gpu_hours", "max_gpu_hours"}
_MAX_EXPONENT = 10000
# Leave room for both ends of the supported exponent range and JSON punctuation.
_MAX_LITERAL = 2 * _MAX_EXPONENT + 32
_INT_DIGITS = min(sys.get_int_max_str_digits() or 4300, 4300)
_INT_LIMIT = 10 ** _INT_DIGITS
_MAX_COUNT_EXPANSION = 2 * 1024 * 1024
_MEASUREMENTS = {
    "measurements": {"value", "tolerance", "denominator"},
    "comparison": {"expected", "observed", "tolerance", "denominator", "observed_denominator"},
}


def _bounded(value):
    # Bound expansion before building integers or rational denominators.
    return value.is_finite() and max(abs(value.adjusted()), abs(value.as_tuple().exponent)) <= _MAX_EXPONENT


def finite(value):
    return (type(value) in (int, Fraction) or
            type(value) is float and math.isfinite(value) or
            type(value) is Decimal and _bounded(value))


def measurement_number(value):
    """Only finite, serializable base-ten inputs. Never coerce bool or a string."""
    if type(value) is int:
        return -_INT_LIMIT < value < _INT_LIMIT
    return type(value) in (float, Decimal) and finite(value)


def number(value):
    # Floats from Python callers have already been rounded.
    return Fraction(str(value)) if type(value) is float else Fraction(value)


def decimal(text):
    if len(text) > _MAX_LITERAL or "_" in text:
        raise ValueError("数值无效")
    try:
        value = Decimal(text)
    except InvalidOperation:
        raise ValueError("数值无效") from None
    if not _bounded(value):
        raise ValueError("数值超出支持范围")
    return value


def _integer(text):
    if len(text.removeprefix("-")) > _INT_DIGITS:
        raise ValueError("整数超出支持范围")
    return int(text)


def _resource(value, key, parent, stored):
    if key in _COUNTS and not stored and value == value.to_integral_value():
        return int(value)
    if key == "max_minutes" and value:
        # Dispatcher multiplies this by 60 and subtracts float elapsed seconds.
        return Fraction(value)
    if key == "reserved_hours" or (key == "gpu_hours" and "allocations" in parent):
        # Keep the public Python display type whenever it round-trips.
        approx = float(value)
        return approx if Decimal(repr(approx)) == value else value
    if key in _HOURS or (key == "minutes" and "gpus" in parent):
        return value
    if key == "actual" and parent.get("actual_exact"):
        return value
    return _as_float(value)


def _as_float(value):
    approx = float(value)
    if not math.isfinite(approx):
        raise ValueError("浮点数超出支持范围")
    return approx


def loads(text, *, object_pairs_hook=None, stored=False, model=False):
    """Decode measurement rows exactly, leaving ordinary JSON schemas unchanged."""
    # Many compact count tokens must not expand into an enormous receipt.
    extra_digits = 0

    def convert(item, collection=None):
        nonlocal extra_digits
        if isinstance(item, dict):
            # Also cover a single row or a list decoded without its wrapper.
            if collection is None and {"metric", "scope", "unit", "denominator"} <= item.keys():
                collection = "measurements" if "value" in item else "comparison"
            fields = _MEASUREMENTS.get(collection, ())
            for key, value in item.items():
                if type(value) is not Decimal:
                    item[key] = convert(value, key)
                elif key in fields:
                    # Never truncate a fractional count. Validation rejects it.
                    if key == "denominator" and not stored and value == value.to_integral_value():
                        extra_digits += max(0, value.as_tuple().exponent)
                        if value.adjusted() >= _INT_DIGITS or extra_digits > _MAX_COUNT_EXPANSION:
                            raise ValueError("分母超出支持范围")
                        item[key] = int(value)
                elif model:
                    item[key] = _as_float(value)
                else:
                    item[key] = _resource(value, key, item, stored)
        elif isinstance(item, list):
            for i, value in enumerate(item):
                item[i] = convert(value, collection)
        elif type(item) is Decimal:
            return _as_float(item)
        return item

    return convert(json.loads(text, parse_float=decimal, parse_int=_integer, parse_constant=decimal,
                              object_pairs_hook=object_pairs_hook))


def _decimal_ratio(value):
    # A finite decimal with denominator 2**a * 5**b needs at most
    # max(a,b) fractional places. A bit-length bound also covers the integer part.
    with localcontext() as ctx:
        ctx.prec = value.numerator.bit_length() + value.denominator.bit_length() + 1
        return Decimal(value.numerator) / Decimal(value.denominator)


def display(value):
    """Keep terminating totals exact. A recurring reservation is display-only."""
    if value.denominator == 1:
        return value.numerator
    result = _decimal_ratio(value)
    if Fraction(result) != value:
        return float(value)
    approx = float(result)
    if math.isfinite(approx) and Decimal(str(approx)) == result:
        return approx
    return result


def _literal(value):
    if type(value) is Fraction:
        exact = _decimal_ratio(value)
        if Fraction(exact) != value:
            raise ValueError("不能以有限小数存储该分数")
        value = exact
    if not _bounded(value):
        raise ValueError("数值超出支持范围")
    # Preserve the original canonical JSON spelling of legacy floats, including
    # 1.0, -0.0 and 1e-07, only when it denotes exactly the same decimal.
    approx = float(value)
    if math.isfinite(approx) and Decimal(repr(approx)) == value:
        return repr(approx)
    # A decimal with a zero exponent may otherwise become an integer token
    # too long for Python's integer parser on the next read.
    return str(value) + (".0" if value.as_tuple().exponent == 0 else "")


def dumps(obj):
    """Emit numeric JSON tokens. Strings and keys always use the JSON encoder."""
    encoder = json.JSONEncoder(ensure_ascii=False, sort_keys=True, allow_nan=False, separators=(",", ":"))

    def encode(value):
        if type(value) in (Decimal, Fraction):
            return _literal(value)
        if isinstance(value, dict):
            if not all(isinstance(key, str) for key in value):
                raise TypeError("JSON 对象需要字符串字段名")
            return "{" + ",".join(encoder.encode(k) + ":" + encode(v)
                                  for k, v in sorted(value.items())) + "}"
        if isinstance(value, (list, tuple)):
            return "[" + ",".join(map(encode, value)) + "]"
        return encoder.encode(value)

    try:
        return encoder.encode(obj)
    except TypeError:
        return encode(obj)


def browser_copy(obj):
    """The display copy uses browser numbers. Never emit non-JSON Infinity."""
    def approximate(token):
        value = float(token)
        return value if math.isfinite(value) else token

    return json.loads(dumps(obj), parse_float=approximate)
