"""Markdown for a decoded JDBC adapter service: findings, SQL, parameters and objects.

Used by the service page under `## Adapter Configuration` and by the facts block of
description files. The SQL template is shown as the free-text policy allows (the secret
guard first); everything else is identifiers and structure from `AdapterDetails.jdbc`,
`jdbc_facts` findings and, for direct FLOW callers, what each call's input map passes into
text substitutions and `$connectionName`.
"""

from __future__ import annotations

import re
from collections.abc import Iterable

from wm_doc.adapters import operation_phrase, statement_label
from wm_doc.effects import call_inputs
from wm_doc.ir import FlowService, JdbcServiceConfig, TextDisclosure
from wm_doc.jdbc_facts import (
    KIND_LABELS,
    AdapterUse,
    JdbcFinding,
    adapter_findings,
    adapter_uses,
    bind_links,
    key_findings,
    shown_conditions,
    statement_shape,
    substitution_links,
    use_findings,
)


def render_key_findings(service: FlowService, callers: Iterable[FlowService] = ()) -> str:
    """What a reader of an adapter service page should check first; "" when there is nothing."""
    uses, _ = adapter_uses(service, callers, call_inputs)
    found = key_findings(adapter_findings(service) + use_findings(uses))
    return "\n".join(f"- **{KIND_LABELS[item.kind]}**: {item.text}" for item in found)


def render_jdbc_section(service: FlowService, callers: Iterable[FlowService] = ()) -> str:
    """The JDBC part of an adapter service page; "" when nothing was decoded."""
    details = service.adapter
    config = details.jdbc if details is not None else None
    if details is None or config is None:
        return ""
    if not config.supported:
        return "\n".join(
            [
                "",
                f"The `{config.template_kind}` template is decoded but not interpreted (only "
                "`DynamicSQL` and `CustomSQL` were checked on real samples). Its properties: "
                + (", ".join(f"`{name}`" for name in config.uninterpreted) or "none")
                + ".",
            ]
        )
    uses, hidden = adapter_uses(service, callers, call_inputs)
    lines = ["", "### Findings", ""]
    lines += _finding_lines(adapter_findings(service) + use_findings(uses))
    lines += ["", "### SQL template", ""]
    lines += _sql_lines(config)
    lines += _statement_lines(service)
    lines += _parameter_lines(config)
    lines += _output_lines(config)
    lines += _settings_lines(config)
    lines += _caller_lines(uses, hidden)
    if config.uninterpreted:
        lines += [
            "",
            "Properties not interpreted: "
            + ", ".join(f"`{name}`" for name in config.uninterpreted)
            + ".",
        ]
    if config.issues:
        lines += ["", "Configuration issues: " + "; ".join(config.issues) + "."]
    return "\n".join(lines)


def _fence(text: str) -> str:
    longest = run = 0
    for char in text:
        run = run + 1 if char == "`" else 0
        longest = max(longest, run)
    return "`" * max(3, longest + 1)


def _code(text: str) -> str:
    """`text` as a code span, whatever it holds."""
    ticks = "`" * (max((len(run) for run in re.findall("`+", text)), default=0) + 1)
    return f"{ticks} {text} {ticks}" if "`" in text else f"`{text}`"


def _sql_lines(config: JdbcServiceConfig) -> list[str]:
    sql = config.sql
    if sql is None:
        return ["No SQL template is configured."]
    if sql.disclosure is TextDisclosure.INCLUDED and sql.value is not None:
        fence = _fence(sql.value)
        lines = ["The SQL exactly as configured:", "", f"{fence}sql", sql.value, fence]
        if config.variables:
            lines += [
                "",
                "`${name}` parts are replaced by the text of an input before the statement "
                "runs; `?` are JDBC bind parameters.",
            ]
        return lines
    reason = (
        "withheld because it looks like it holds a secret"
        if sql.disclosure is TextDisclosure.BLOCKED_SECRET
        else "withheld by the free-text policy"
    )
    return [f"The SQL text ({sql.length} characters) is {reason}."]


def _statement_lines(service: FlowService) -> list[str]:
    details = service.adapter
    assert details is not None and details.jdbc is not None
    analysis = details.jdbc.sql_analysis
    if analysis is None:
        return []
    lines = [
        "",
        "### Database operations",
        "",
        f"Statement: {statement_label(analysis.statement)} ({operation_phrase(details)}); "
        f"{_STATUS[analysis.status]} by wm-doc, never executed.",
        "",
    ]
    if analysis.objects:
        lines += ["| Table or view | Schema | Access | Clauses |", "| --- | --- | --- | --- |"]
        lines += [
            f"| `{item.name}` | {f'`{item.schema_name}`' if item.schema_name else '-'} | "
            f"{item.access} | {', '.join(item.clauses)} |"
            for item in analysis.objects
        ]
    else:
        lines.append("No table or view is named in the SQL.")
    if analysis.procedure:
        lines += ["", f"Calls procedure `{analysis.procedure}`."]
    lines += ["", "; ".join(statement_shape(analysis)) + "."]
    conditions = shown_conditions(details.jdbc)
    if conditions:
        lines += [
            "",
            "Values written in the SQL (how they combine, AND, OR or NOT, is in its text):",
            "",
            *(f"- {_code(condition)}" for condition in conditions),
        ]
    if analysis.notes:
        lines += ["", "Notes: " + "; ".join(analysis.notes) + "."]
    return lines


_STATUS = {
    "analysed": "read completely",
    "partial": "read in part (see the notes)",
    "not_analysed": "not read",
}


def _parameter_lines(config: JdbcServiceConfig) -> list[str]:
    lines: list[str] = []
    analysis = config.sql_analysis
    if config.inputs:
        lines += [
            "",
            "### Bind parameters",
            "",
            "Each `?` of the SQL, in order, takes the input at the same position.",
            "",
            "| # | Input field | Java type | JDBC type | In the SQL |",
            "| ---: | --- | --- | --- | --- |",
        ]
        for link in bind_links(config):
            unmatched = analysis is not None and not link.matched
            where = "no matching `?`" if unmatched else link.meets or "-"
            lines.append(
                f"| {link.position} | `{link.field or '-'}` | `{link.field_type or '-'}` | "
                f"`{link.jdbc_type or '-'}` | {where} |"
            )
    if config.variables:
        lines += [
            "",
            "### Text substitutions",
            "",
            "| Variable | Input field | Java type | Where it stands |",
            "| --- | --- | --- | --- |",
        ]
        lines += [
            f"| `${{{item.name}}}` | `{item.field or '-'}` | `{item.field_type or '-'}` | "
            f"{item.stands or 'not in the SQL'} |"
            for item in substitution_links(config)
        ]
    return lines


def _output_lines(config: JdbcServiceConfig) -> list[str]:
    if not config.outputs and not config.sql_output_field:
        return []
    lines = [
        "",
        "### Results",
        "",
        "| # | Column field | JDBC type | Returned as | Type |",
        "| ---: | --- | --- | --- | --- |",
    ]
    lines += [
        f"| {item.position} | `{item.field or '-'}` | `{item.jdbc_type or '-'}` | "
        f"`{item.result_field or '-'}` | `{item.result_type or '-'}` |"
        for item in config.outputs
    ]
    if config.sql_output_field:
        lines += [
            "",
            f"`{config.sql_output_field}` returns the statement as run (a technical output, "
            "not a business result).",
        ]
    return lines


def _settings_lines(config: JdbcServiceConfig) -> list[str]:
    rows = [
        ("Maximum rows", config.max_rows, "0 means no limit is set"),
        ("Query timeout", config.query_timeout, "-1 means the default"),
        ("Row count field", config.result_row_field, "empty means none"),
        ("Metadata version", _text(config.metadata_version), ""),
        ("Adapter service node version", _text(config.node_version), ""),
    ]
    lines = ["", "### Settings", "", "| Setting | Value | Note |", "| --- | --- | --- |"]
    for label, value, note in rows:
        shown = "not set" if value is None else ("(empty)" if value == "" else f"`{value}`")
        lines.append(f"| {label} | {shown} | {note} |")
    return lines


def _text(value: int | None) -> str | None:
    return None if value is None else str(value)


def _finding_lines(findings: list[JdbcFinding]) -> list[str]:
    if not findings:
        return ["None."]
    return [f"- **{KIND_LABELS[item.kind]}**: {item.text} ({item.basis})" for item in findings]


def _caller_lines(uses: list[AdapterUse], hidden: int) -> list[str]:
    if not uses:
        return []
    lines = [
        "",
        "### How callers use it",
        "",
        "From each direct FLOW caller's input map for the call (a field it does not set comes "
        "from the pipeline as it is when the call starts).",
        "",
    ]
    for use in uses:
        loops = "inside " + " > ".join(use.loops) if use.loops else "not inside a loop"
        passes = "; ".join(
            f"`{item.path}` ({item.role}): {item.display or 'not set in its input map'}"
            for item in use.passes
        )
        lines.append(
            f"- `{use.caller}` ({use.call_id}): {loops}" + (f"; {passes}" if passes else "")
        )
    if hidden:
        lines.append(f"- ... and {hidden} more caller(s), not read")
    return lines
