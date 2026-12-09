"""规则校验：把已解析的 dict 转成 Rule，并收集字段级问题。"""

from __future__ import annotations

import re

from .models import MatchSpec, Rule, RuleProblem, Severity, parse_duration

ID_PATTERN = re.compile(r"^[a-z0-9][a-z0-9_]*(\.[a-z0-9][a-z0-9_]*)*$")

_KNOWN_MATCH_KEYS = {"any", "all", "within", "threshold", "context"}


def _problem(level: str, rule_id: str, field: str, message: str) -> RuleProblem:
    return RuleProblem(level=level, rule_id=rule_id, field=field, message=message)


def _as_str_list(value) -> tuple[list[str], bool]:
    if isinstance(value, str):
        return [value], False
    if not isinstance(value, list):
        return [], False
    out = []
    for item in value:
        if not isinstance(item, str):
            return [], False
        out.append(item)
    return out, True


def validate_rule_dict(raw: dict, *, source: str = "") -> tuple[Rule | None, list[RuleProblem]]:
    """校验单条规则。返回 (Rule, 问题列表)；存在 error 级问题时 Rule 为 None。"""
    problems: list[RuleProblem] = []
    if not isinstance(raw, dict):
        return None, [_problem("error", "", "", "规则条目必须是映射（key: value）")]

    rule_id = raw.get("id")
    rid = rule_id if isinstance(rule_id, str) else ""
    if not rid:
        problems.append(_problem("error", rid, "id", "缺少必填字段 id"))
    elif not ID_PATTERN.match(rid):
        problems.append(
            _problem("error", rid, "id", "id 仅含小写字母、数字、下划线，可用点分隔")
        )

    title = raw.get("title")
    if not isinstance(title, str) or not title.strip():
        problems.append(_problem("error", rid, "title", "title 必须是非空字符串"))

    severity_raw = raw.get("severity")
    severity = None
    try:
        severity = Severity(severity_raw)
    except (ValueError, TypeError):
        allowed = "、".join(s.value for s in Severity)
        problems.append(_problem("error", rid, "severity", f"severity 必须是 {allowed} 之一"))

    tags: tuple[str, ...] = ()
    if "tags" in raw:
        tags_list, ok = _as_str_list(raw["tags"])
        if not ok:
            problems.append(_problem("error", rid, "tags", "tags 必须是字符串数组"))
        else:
            tags = tuple(tags_list)

    match_spec = None
    match_raw = raw.get("match")
    if not isinstance(match_raw, dict):
        problems.append(_problem("error", rid, "match", "match 必须是映射"))
    else:
        match_spec, match_problems = _validate_match(rid, match_raw)
        problems.extend(match_problems)

    explain = raw.get("explain")
    if not isinstance(explain, str) or not explain.strip():
        problems.append(_problem("error", rid, "explain", "explain 必须是非空字符串"))

    action = raw.get("action")
    if not isinstance(action, str) or not action.strip():
        problems.append(_problem("error", rid, "action", "action 必须是非空字符串"))

    refs: tuple[str, ...] = ()
    if "refs" in raw:
        refs_list, ok = _as_str_list(raw["refs"])
        if not ok:
            problems.append(_problem("error", rid, "refs", "refs 必须是字符串数组"))
        else:
            refs = tuple(refs_list)

    enabled = raw.get("enabled", True)
    if not isinstance(enabled, bool):
        problems.append(_problem("error", rid, "enabled", "enabled 必须是布尔值"))

    if any(p.level == "error" for p in problems):
        return None, problems

    rule = Rule(
        id=rid,
        title=title.strip(),
        severity=severity,
        tags=tags,
        match=match_spec,
        explain=explain.strip(),
        action=action.strip(),
        refs=refs,
        enabled=enabled,
        source=source,
    )
    return rule, problems


def _validate_match(rule_id: str, match_raw: dict) -> tuple[MatchSpec | None, list[RuleProblem]]:
    problems: list[RuleProblem] = []
    for key in match_raw:
        if key not in _KNOWN_MATCH_KEYS:
            problems.append(_problem("warning", rule_id, f"match.{key}", f"未知字段 {key} 将被忽略"))

    any_patterns, any_ok = _as_str_list(match_raw.get("any", []))
    all_patterns, all_ok = _as_str_list(match_raw.get("all", []))
    if not any_ok:
        problems.append(_problem("error", rule_id, "match.any", "any 必须是字符串数组"))
    if not all_ok:
        problems.append(_problem("error", rule_id, "match.all", "all 必须是字符串数组"))

    if any_patterns and all_patterns:
        problems.append(_problem("error", rule_id, "match", "any 与 all 只能二选一"))
    if not any_patterns and not all_patterns:
        problems.append(_problem("error", rule_id, "match", "any 与 all 至少提供一个非空模式"))

    for field, patterns in (("any", any_patterns), ("all", all_patterns)):
        for pattern in patterns:
            if not pattern.strip():
                problems.append(_problem("error", rule_id, f"match.{field}", "匹配模式不能为空字符串"))
                continue
            try:
                re.compile(pattern)
            except re.error as exc:
                problems.append(
                    _problem("error", rule_id, f"match.{field}", f"正则无法编译：{pattern!r}（{exc}）")
                )

    within = match_raw.get("within", "")
    if within is not None and not isinstance(within, str):
        problems.append(_problem("error", rule_id, "match.within", "within 必须是 5m/30s 这类字符串"))
        within = ""
    within = within or ""

    threshold = match_raw.get("threshold", 0)
    if threshold is None:
        threshold = 0
    if not isinstance(threshold, int) or isinstance(threshold, bool):
        problems.append(_problem("error", rule_id, "match.threshold", "threshold 必须是整数"))
        threshold = 0
    elif threshold < 1 and within:
        problems.append(_problem("error", rule_id, "match.threshold", "设置 within 时 threshold 需 >= 1"))

    if within and threshold < 1:
        problems.append(_problem("error", rule_id, "match.within", "within 需要同时提供 threshold"))
    if threshold >= 1 and not within:
        problems.append(_problem("error", rule_id, "match.threshold", "threshold 需要同时提供 within"))
    if within:
        try:
            parse_duration(within)
        except ValueError as exc:
            problems.append(_problem("error", rule_id, "match.within", str(exc)))

    context = match_raw.get("context", 0)
    if context is None:
        context = 0
    if not isinstance(context, int) or isinstance(context, bool) or context < 0:
        problems.append(_problem("error", rule_id, "match.context", "context 必须是非负整数"))
        context = 0

    if any(p.level == "error" for p in problems):
        return None, problems

    return (
        MatchSpec(
            any=tuple(any_patterns),
            all=tuple(all_patterns),
            within=within,
            threshold=threshold,
            context=context,
        ),
        problems,
    )
