#!/usr/bin/env python3
"""
Module 4: BIZ Layer Parser
Input : Cls*.cs  (BIZ / business logic class)
Output: JSON with class info and, per public method:
          - stored procedure name
          - DSSQLParam list (name, direction, value_expr, dto_field)
          - output parameter reads back into the DTO object
          - execute type (NonQuery / Reader / Scalar)
          - exception handling flag

Approach: Regex over comment-stripped C# source (no external dependencies).
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path
from typing import Any


# ─── Re-use comment stripper from codebehind_parser ─────────────────────────

def _strip_comments(src: str) -> str:
    """Remove // and /* */ comments while preserving string literals."""
    result: list[str] = []
    i = 0
    n = len(src)

    while i < n:
        if src[i] == '"':
            j = i + 1
            while j < n:
                if src[j] == '\\':
                    j += 2
                    continue
                if src[j] == '"':
                    j += 1
                    break
                j += 1
            result.append(src[i:j])
            i = j
        elif src[i] == "'":
            j = i + 1
            while j < n:
                if src[j] == '\\':
                    j += 2
                    continue
                if src[j] == "'":
                    j += 1
                    break
                j += 1
            result.append(src[i:j])
            i = j
        elif src[i] == '@' and i + 1 < n and src[i + 1] == '"':
            j = i + 2
            while j < n:
                if src[j] == '"':
                    if j + 1 < n and src[j + 1] == '"':
                        j += 2
                        continue
                    j += 1
                    break
                j += 1
            result.append(src[i:j])
            i = j
        elif src[i:i+2] == '//':
            j = src.find('\n', i)
            result.append('\n' if j != -1 else '')
            i = j + 1 if j != -1 else n
        elif src[i:i+2] == '/*':
            j = src.find('*/', i + 2)
            newlines = src[i: (j + 2 if j != -1 else n)].count('\n')
            result.append('\n' * newlines)
            i = j + 2 if j != -1 else n
        else:
            result.append(src[i])
            i += 1

    return ''.join(result)


# ─── Method body extractor ────────────────────────────────────────────────────

def _extract_body(src: str, start: int) -> tuple[str, int]:
    """Extract from opening '{' at `start`; return (body, end_pos)."""
    depth = 0
    i     = start
    while i < len(src):
        ch = src[i]
        if ch == '{':
            depth += 1
        elif ch == '}':
            depth -= 1
            if depth == 0:
                return src[start: i + 1], i + 1
        elif ch == '"':
            i += 1
            while i < len(src):
                if src[i] == '\\':
                    i += 1
                elif src[i] == '"':
                    break
                i += 1
        i += 1
    return src[start:], len(src)


# ─── Class-level info ─────────────────────────────────────────────────────────

_NS_RE  = re.compile(r'namespace\s+([\w.]+)', re.MULTILINE)
_CLS_RE = re.compile(
    r'public\s+(?:(?:static|abstract|sealed|partial)\s+)*class\s+(\w+)',
    re.MULTILINE,
)


def _parse_class_info(src: str) -> dict:
    ns_m  = _NS_RE.search(src)
    cls_m = _CLS_RE.search(src)
    return {
        'namespace':  ns_m.group(1)  if ns_m  else '',
        'class_name': cls_m.group(1) if cls_m else '',
    }


# ─── Method scanner ───────────────────────────────────────────────────────────

_METHOD_RE = re.compile(
    r'public\s+'
    r'(?:(?:static|virtual|override|async|sealed|new)\s+)*'
    r'([\w<>\[\]?.,\s]+?)'       # return type
    r'\s+(\w+)'                  # method name
    r'\s*\(([^)]*)\)'            # parameter list
    r'\s*(?:where[^{]+)?'
    r'\s*\{',
    re.MULTILINE,
)


def _scan_public_methods(src: str) -> list[dict]:
    methods: list[dict] = []
    for m in _METHOD_RE.finditer(src):
        brace_pos = src.rfind('{', m.start(), m.end())
        body, end = _extract_body(src, brace_pos)
        methods.append({
            'return_type': m.group(1).strip(),
            'name':        m.group(2),
            'params_raw':  m.group(3).strip(),
            'body':        body,
        })
    return methods


# ─── SP-call patterns ─────────────────────────────────────────────────────────

# ExecuteNonQuery(cmd, "sp_name", CommandType.StoredProcedure, list)
# ExecuteReader(cmd, "sp_name", ...)
# ExecuteScalar(cmd, "sp_name", ...)
_EXECUTE_RE = re.compile(
    r'\.(Execute(NonQuery|Reader|Scalar|DataTable|DataSet))\s*\('
    r'[^,]+,\s*'           # first arg (command object)
    r'"([^"]+)"',          # second arg = SP name
    re.IGNORECASE,
)

# new DSSQLParam("param_name", value_expr)
# new DSSQLParam("param_name", value_expr, ParameterDirection.Output)
# Also handles:
#   new DSSQLParam("param_name", DBNull.Value, ParameterDirection.Output)
#   new DSSQLParam("param_name", obj.FIELD)
_PARAM_RE = re.compile(
    r'new\s+DSSQLParam\s*\(\s*'
    r'"([^"]+)"'                 # param name
    r'\s*,\s*'
    r'((?:[^,()]+|(?:\([^)]*\)))+?)'   # value expression (handles nested parens)
    r'(?:\s*,\s*ParameterDirection\.(\w+))?'  # optional direction
    r'\s*\)',
    re.DOTALL,
)

# Read back output params:
#   obj.FIELD = cmd.Parameters["param_name"].Value.ToString();
#   obj.FIELD = cmd.Parameters["param_name"].Value;
_OUTPUT_READ_RE = re.compile(
    r'([\w.]+)\s*=\s*'                         # assignment target (obj.FIELD)
    r'(?:\w+\.)?Parameters\s*\[\s*"([^"]+)"\s*\]'  # .Parameters["name"]
    r'\.Value'
    r'(?:\.ToString\(\))?'
    r'\s*;',
)

# Read back from DataTable rows:
#   obj.FIELD = dt.Rows[0]["COL"].ToString();
_DT_ROW_READ_RE = re.compile(
    r'([\w.]+)\s*=\s*'
    r'\w+\.Rows\s*\[\s*\d+\s*\]\s*\[\s*"([^"]+)"\s*\]'
    r'(?:\.ToString\(\))?'
    r'\s*;',
)

# Exception handling: ExceptionPolicy.HandleException(...)
_EXCEPTION_RE = re.compile(r'ExceptionPolicy\s*\.\s*HandleException', re.IGNORECASE)

# try { ... } catch
_TRY_CATCH_RE = re.compile(r'\btry\s*\{', re.IGNORECASE)


def _parse_params(raw: str) -> list[dict]:
    if not raw.strip():
        return []
    params = []
    for part in raw.split(','):
        part = part.strip()
        if not part:
            continue
        tokens = part.rsplit(None, 1)
        if len(tokens) == 2:
            params.append({'type': tokens[0].strip(), 'name': tokens[1].strip()})
        else:
            params.append({'type': '', 'name': tokens[0] if tokens else ''})
    return params


def _infer_dto_field(value_expr: str) -> str:
    """
    If value_expr looks like  'obj.FIELD_NAME'  or  'objXxx.FIELD_NAME',
    extract FIELD_NAME as the DTO field hint.
    Returns '' if the value is a literal, DBNull, or unknown.
    """
    ve = value_expr.strip()
    if ve in ('DBNull.Value', 'null', '""', "''"):
        return ''
    # obj.PROPERTY style
    m = re.match(r'\w+\.(\w+)$', ve)
    if m:
        return m.group(1)
    return ''


# ─── Method analyser ─────────────────────────────────────────────────────────

def _analyse_method(method: dict) -> dict:
    body = method['body']
    name = method['name']

    # ── Stored procedure calls ──────────────────────────────────────────
    sp_calls: list[dict] = []
    for m in _EXECUTE_RE.finditer(body):
        sp_calls.append({
            'execute_type': m.group(2),   # NonQuery / Reader / Scalar etc.
            'sp_name':      m.group(3),
        })

    # Primary SP is the first Execute* call (most BIZ methods have one)
    primary_sp   = sp_calls[0]['sp_name']   if sp_calls else ''
    execute_type = sp_calls[0]['execute_type'] if sp_calls else ''

    # ── DSSQLParam list ─────────────────────────────────────────────────
    sp_parameters: list[dict] = []
    for m in _PARAM_RE.finditer(body):
        param_name  = m.group(1)
        value_expr  = re.sub(r'\s+', ' ', m.group(2)).strip()
        direction   = m.group(3) or 'Input'
        dto_field   = _infer_dto_field(value_expr)

        sp_parameters.append({
            'param_name':  param_name,
            'direction':   direction,
            'value_expr':  value_expr,
            'dto_field':   dto_field,
        })

    # ── Output parameter reads ──────────────────────────────────────────
    output_reads: list[dict] = []
    for m in _OUTPUT_READ_RE.finditer(body):
        output_reads.append({
            'assignment_target': m.group(1).strip(),
            'param_name':        m.group(2),
        })

    # ── DataTable row reads (for ExecuteReader/DataTable) ───────────────
    dt_row_reads: list[dict] = []
    for m in _DT_ROW_READ_RE.finditer(body):
        dt_row_reads.append({
            'assignment_target': m.group(1).strip(),
            'column_name':       m.group(2),
        })

    # ── Exception handling ──────────────────────────────────────────────
    has_exception_policy = bool(_EXCEPTION_RE.search(body))
    has_try_catch        = bool(_TRY_CATCH_RE.search(body))

    return {
        'method_name':      name,
        'return_type':      method['return_type'],
        'parameters':       _parse_params(method['params_raw']),
        'stored_procedure': primary_sp,
        'execute_type':     execute_type,
        'all_sp_calls':     sp_calls,
        'sp_parameters':    sp_parameters,
        'output_reads':     output_reads,
        'dt_row_reads':     dt_row_reads,
        'exception_handling': {
            'has_exception_policy': has_exception_policy,
            'has_try_catch':        has_try_catch,
        },
    }


# ─── Public API ───────────────────────────────────────────────────────────────

def parse(cs_path: str) -> dict:
    """
    Parse a BIZ layer Cls*.cs file.

    Returns a JSON-serialisable dict with keys:
        file, class_info, service_methods.
    """
    path = Path(cs_path)
    raw  = path.read_text(encoding='utf-8', errors='ignore')
    src  = _strip_comments(raw)

    class_info  = _parse_class_info(src)
    raw_methods = _scan_public_methods(src)
    service_methods = [_analyse_method(m) for m in raw_methods]

    # Summary stats
    sp_names = [m['stored_procedure'] for m in service_methods if m['stored_procedure']]
    total_params = sum(len(m['sp_parameters']) for m in service_methods)
    output_params = sum(
        sum(1 for p in m['sp_parameters'] if p['direction'] != 'Input')
        for m in service_methods
    )

    return {
        'file':            path.name,
        'class_info':      class_info,
        'service_methods': service_methods,
        'summary': {
            'total_methods':       len(service_methods),
            'methods_with_sp':     len(sp_names),
            'unique_sps':          len(set(sp_names)),
            'total_sp_params':     total_params,
            'output_params':       output_params,
            'stored_procedures':   list(dict.fromkeys(sp_names)),
        },
    }


# ─── CLI ─────────────────────────────────────────────────────────────────────

def main() -> None:
    if len(sys.argv) < 2:
        print('Usage: biz_parser.py <ClsSomething.cs> [output.json]')
        sys.exit(1)

    result   = parse(sys.argv[1])
    out_path = (
        sys.argv[2]
        if len(sys.argv) > 2
        else str(Path(sys.argv[1]).with_suffix('.biz.json'))
    )

    with open(out_path, 'w', encoding='utf-8') as f:
        json.dump(result, f, indent=2, ensure_ascii=False)

    s = result['summary']
    cls = result['class_info']
    print(f"Parsed : {result['file']}")
    print(f"  Class          : {cls['namespace']}.{cls['class_name']}")
    print(f"  Public methods : {s['total_methods']}")
    print(f"  Methods w/ SP  : {s['methods_with_sp']}")
    print(f"  Unique SPs     : {s['unique_sps']}")
    print(f"  SP params      : {s['total_sp_params']}  ({s['output_params']} output)")
    print(f"  SPs found      : {', '.join(s['stored_procedures']) or '—'}")
    print(f"  Output         : {out_path}")


if __name__ == '__main__':
    main()
