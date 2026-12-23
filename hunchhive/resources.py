"""检验未来验证方案的资源需求。缺失值和 None 表示未知。"""

from fractions import Fraction
import math

_KEYS = {"gpus", "gpu_hours", "hours", "assets"}
_NUMBERS = ("gpus", "gpu_hours", "hours")


def _number(value: int | float) -> Fraction:
    # 保留十进制输入的含义，避免乘法溢出。
    return Fraction(str(value))


def _exceeds(a: Fraction, b: Fraction) -> bool:
    # Never waive an excess on an integral boundary, even for very large integers.
    if a <= b:
        return False
    if a.denominator == 1 or b.denominator == 1:
        return True
    # Only non-integral binary-float arithmetic (e.g. 0.1 + 0.2) may round
    # to an immediately adjacent value. Bound this by one representable step,
    # not a relative tolerance that grows to multiple whole hours.
    try:
        step = min(math.ulp(float(a)), math.ulp(float(b)))
    except OverflowError:
        return True
    return a - b > Fraction.from_float(step)


def _validate_fields(values: dict, allowed: set[str], label: str) -> None:
    if not isinstance(values, dict):
        raise ValueError(f"{label}必须是字典")
    if set(values) - allowed:
        raise ValueError(f"{label}含有未知字段")
    for key in _NUMBERS:
        value = values.get(key)
        if value is None:
            continue
        if key == "gpus":
            valid = type(value) is int and value >= 0
        else:
            valid = (type(value) in (int, float) and value >= 0
                     and (type(value) is int or math.isfinite(value)))
        if not valid:
            raise ValueError(f"{label}的 {key} 必须是非负有限"
                             + ("整数" if key == "gpus" else "数值"))
    assets = values.get("assets")
    if assets is not None and (
        not isinstance(assets, list)
        or any(not isinstance(a, str) or not a.strip() for a in assets)
    ):
        raise ValueError(f"{label}的 assets 必须是非空字符串列表")


def validate_limits(limits: dict) -> None:
    """校验已提供的预算字段，允许缺失或 None。"""
    _validate_fields(limits, _KEYS, "预算")


def _validate_option(option: dict) -> None:
    _validate_fields(option, _KEYS | {"name", "sufficient"}, "方案")
    if option.get("name") is not None and (
        not isinstance(option["name"], str) or not option["name"].strip()
    ):
        raise ValueError("方案名称必须是非空字符串")
    if option.get("sufficient") is not None and type(option["sufficient"]) is not bool:
        raise ValueError("sufficient 必须是布尔值")
    g, h, t = (option.get(k) for k in ("gpus", "gpu_hours", "hours"))
    if h is not None and (g == 0 or t == 0) and h > 0:
        raise ValueError("零卡数或零时长不能消耗正卡时")
    if all(v is not None for v in (g, h, t)):
        if _exceeds(_number(h), _number(g) * _number(t)):
            raise ValueError("方案卡时超过卡数与时长的乘积")


def assess(limits: dict, options: list[dict] | None) -> dict:
    """按可替代方案判断完整主张的可行性。无效输入抛出 ValueError。"""
    validate_limits(limits)
    if options is None:
        return {"status": "unknown", "reasons": ["尚未调查可能的验证方案"]}
    if not isinstance(options, list):
        raise ValueError("方案必须是列表")
    for option in options:
        _validate_option(option)

    reasons = []
    statuses = []
    labels = {"gpus": "卡数", "gpu_hours": "卡时", "hours": "墙钟小时"}
    for i, option in enumerate(options, 1):
        name = option.get("name") or f"方案 {i}"
        failures, missing = [], []
        if option.get("sufficient") is False:
            failures.append("只能支持部分主张，无法检验完整主张")
        elif option.get("sufficient") is None:
            missing.append("能否检验完整主张")
        for key in _NUMBERS:
            need, limit = option.get(key), limits.get(key)
            if need is None:
                missing.append(f"所需{labels[key]}")
            elif limit is None:
                if need != 0:
                    missing.append(f"可用{labels[key]}")
            elif (need > limit if key == "gpus" else
                  _exceeds(_number(need), _number(limit))):
                failures.append(f"{labels[key]}超出预算")
        # 即使某项需求未知，已知的卡数和时间上界也可能排除该方案。
        capacity = []
        for key in ("gpus", "hours"):
            bounds = [v for v in (option.get(key), limits.get(key)) if v is not None]
            capacity.append(_number(min(bounds)) if bounds else None)
        gpu_hours = option.get("gpu_hours")
        # Zero cards or zero time bounds capacity by zero even when the other bound is absent.
        ceiling = (Fraction(0) if 0 in capacity else
                   capacity[0] * capacity[1] if None not in capacity else None)
        if gpu_hours is not None and ceiling is not None and _exceeds(_number(gpu_hours), ceiling):
            failures.append("可用卡数与时长不足以完成所需卡时")
        need_assets, available = option.get("assets"), limits.get("assets")
        if need_assets is None:
            missing.append("所需资产")
        elif need_assets and available is None:
            missing.append("可用资产")
        elif available is not None:
            absent = sorted(set(need_assets) - set(available))
            if absent:
                failures.append("缺少资产 " + "、".join(absent))
        status = "infeasible" if failures else "unknown" if missing else "feasible"
        statuses.append(status)
        detail = failures + (["待核查 " + "、".join(missing)] if missing else [])
        reasons.append(f"{name}：{'；'.join(detail) if detail else '资源满足完整检验需求'}")
    if "feasible" in statuses:
        status = "feasible"
    elif "unknown" in statuses:
        status = "unknown"
    else:
        status = "infeasible"
    if not statuses:
        reasons.append("已列明的验证方案集合为空，当前没有可以执行的路径")
    return {"status": status, "reasons": reasons}


def reserved_hours(job):
    """The source of truth is the number of devices and duration, not display precision."""
    return job["gpus"] * _number(job["minutes"]) / 60


def actual_hours(job):
    value = job["actual"]
    reservation = reserved_hours(job)
    # A user may settle using the exact display of a recurring fraction of an hour.
    return reservation if value == float(reservation) else _number(value)


def charged(p, *, count_pending=False):
    total = Fraction(0)
    for job in p.get("allocations", []):
        if job.get("closed_at"):
            total += actual_hours(job)
        elif count_pending:
            total += reserved_hours(job)
    return total


def within_allowance(p, request=None):
    total = charged(p, count_pending=True)
    if request is not None:
        total += reserved_hours(request)
    return total <= _number(p["budget"]["max_gpu_hours"])
