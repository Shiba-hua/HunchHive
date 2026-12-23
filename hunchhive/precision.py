"""Exact resource numbers at the JSON and ledger boundaries."""
from decimal import Decimal, InvalidOperation, localcontext
from fractions import Fraction
import json
import math


_COUNTS = {"gpus", "max_gpus", "max_workers", "max_calls"}
_HOURS = {"hours", "gpu_hours", "max_gpu_hours"}
_MAX_EXPONENT = 10000


def _bounded(value):
    # Bound expansion before building integers or rational denominators.
    return value.is_finite() and max(abs(value.adjusted()), abs(value.as_tuple().exponent)) <= _MAX_EXPONENT


def finite(value):
    return (type(value) in (int, Fraction) or
            type(value) is float and math.isfinite(value) or
            type(value) is Decimal and _bounded(value))


def number(value):
    # Floats from Python callers have already been rounded.
    return Fraction(str(value)) if type(value) is float else Fraction(value)


def decimal(text):
    if "_" in text:
        raise ValueError("资源数值无效")
    try:
        value = Decimal(text)
    except InvalidOperation:
        raise ValueError("资源数值无效") from None
    if not _bounded(value):
        raise ValueError("资源数值超出支持范围")
    return value


def loads(text, *, object_pairs_hook=None, stored=False):
    """Keep decimals only in resource fields. Other schemas still expect floats."""
    def convert(item, key=None, parent=None):
        if isinstance(item, dict):
            for k, v in item.items():
                item[k] = convert(v, k, item)
        elif isinstance(item, list):
            for i, v in enumerate(item):
                item[i] = convert(v)
        elif type(item) is Decimal:
            if key in _COUNTS and not stored and item == item.to_integral_value():
                return int(item)
            if key == "max_minutes" and item:
                # Dispatcher multiplies this by 60 and subtracts float elapsed seconds.
                return Fraction(item)
            if key == "reserved_hours" or (key == "gpu_hours" and "allocations" in parent):
                # Keep the public Python display type whenever it round-trips.
                approx = float(item)
                return approx if Decimal(repr(approx)) == item else item
            if key in _HOURS or (key == "minutes" and "gpus" in parent):
                return item
            if key == "actual" and parent.get("actual_exact"):
                return item
            return float(item)
        return item

    return convert(json.loads(text, parse_float=decimal, object_pairs_hook=object_pairs_hook))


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
        raise ValueError("资源数值超出支持范围")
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
