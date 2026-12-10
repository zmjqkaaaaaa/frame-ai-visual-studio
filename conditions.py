"""Validate reusable image and parameter conditions, then route to one branch."""

from decimal import Decimal, InvalidOperation
from fractions import Fraction
from operator import eq, ge, gt, le, lt, ne
import re

import projects
from accounts import RuleError


COMPARISONS = {"eq": eq, "ne": ne, "gt": gt, "gte": ge, "lt": lt, "lte": le}
IMAGE_FIELDS = {"image.direction", "image.width", "image.height", "image.ratio"}
BRANCHES = ("satisfied", "unsatisfied")


def number(value):
    try:
        raw = str(value)
        if isinstance(value, bool) or not re.fullmatch(r"-?[0-9]{1,15}(?:\.[0-9]{1,9})?", raw):
            raise InvalidOperation
        return Fraction(Decimal(raw))
    except (InvalidOperation, ValueError):
        raise RuleError("条件需要有效的数值。") from None


def evaluate(rule, *, image_bytes=None, parameters=None):
    """Return the branch key. Invalid conditions raise before any branch runs."""
    if not isinstance(rule, dict) or not isinstance(rule.get("op"), str) or rule["op"] not in COMPARISONS:
        raise RuleError("条件的比较方式无效。")
    field, op, expected = rule.get("field"), rule["op"], rule.get("value")
    if field == "parameter":
        key = rule.get("key")
        if not isinstance(key, str) or not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_.-]{0,95}", key):
            raise RuleError("运行参数名无效。")
        if type(expected) not in (str, bool, int, float, Decimal):
            raise RuleError("运行参数只支持文本、布尔值和数字。")
        if isinstance(expected, (bool, str)) and op not in ("eq", "ne"):
            raise RuleError("文本或布尔值条件只能判断相等或不相等。")
        if parameters is None or key not in parameters:
            return "unsatisfied"
        actual = parameters[key]
        if isinstance(expected, bool):
            if not isinstance(actual, bool):
                return "unsatisfied"
        elif isinstance(expected, str):
            if not isinstance(actual, str):
                return "unsatisfied"
        else:
            if type(actual) not in (int, float, Decimal):
                return "unsatisfied"
            actual, expected = number(actual), number(expected)
    elif isinstance(field, str) and field in IMAGE_FIELDS:
        if image_bytes is None:
            return "unsatisfied"
        _, width, height, _ = projects.decode_reference(image_bytes, 28_000_000)
        if field == "image.direction":
            if expected not in ("landscape", "portrait", "square") or op not in ("eq", "ne"):
                raise RuleError("图片方向只能与横图、竖图或方图比较。")
            actual = "landscape" if width > height else "portrait" if height > width else "square"
        elif field == "image.ratio":
            actual = Fraction(width, height)
            if isinstance(expected, str) and (parts := re.fullmatch(r"([1-9][0-9]{0,7}):([1-9][0-9]{0,7})", expected)):
                expected = Fraction(int(parts[1]), int(parts[2]))
            else:
                expected = number(expected)
            if expected <= 0:
                raise RuleError("宽高比必须大于零。")
        else:
            actual = width if field == "image.width" else height
            expected = number(expected)
            if expected.denominator != 1 or expected <= 0:
                raise RuleError("宽高像素条件必须为正整数。")
    else:
        raise RuleError("请选择有效的条件字段。")
    return BRANCHES[0] if COMPARISONS[op](actual, expected) else BRANCHES[1]


def guarded_image_call(rule, invoke, *, image_bytes=None, parameters=None):
    """Dispatch a protected image operation only on the satisfied path."""
    branch = evaluate(rule, image_bytes=image_bytes, parameters=parameters)
    return {"branch": branch, "result": invoke() if branch == "satisfied" else None}
