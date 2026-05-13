#!/usr/bin/env python3
"""
Module 3: Code-Behind Parser
Input : .aspx.cs file (C# code-behind)
Output: JSON with class info, event handlers, helper methods,
        session usage, control property reads/writes, and BIZ method calls.

Approach: Regex over stripped C# source (no tree-sitter dependency).
          Brace-counting is used to isolate method bodies reliably.
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path
from typing import Any


# ─── C# source pre-processing ────────────────────────────────────────────────

def _strip_comments(src: str) -> str:
    """Remove // single-line and /* */ multi-line comments, preserve string literals."""
    result: list[str] = []
    i = 0
    n = len(src)

    while i < n:
        # String literal – preserve verbatim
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
        # Char literal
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
        # Verbatim string @"..."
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
        # Single-line comment
        elif src[i:i+2] == '//':
            j = src.find('\n', i)
            result.append('\n' if j != -1 else '')
            i = j + 1 if j != -1 else n
        # Multi-line comment
        elif src[i:i+2] == '/*':
            j = src.find('*/', i + 2)
            newlines = src[i: j + 2 if j != -1 else n].count('\n')
            result.append('\n' * newlines)
            i = j + 2 if j != -1 else n
        else:
            result.append(src[i])
            i += 1

    return ''.join(result)


# ─── Method body extractor (brace-counter) ───────────────────────────────────

def _extract_body(src: str, start: int) -> tuple[str, int]:
    """
    From `start` (position of the opening '{'), extract the full method body
    including the braces. Returns (body_string, end_position).
    """
    depth = 0
    i = start

    while i < len(src):
        ch = src[i]
        if ch == '{':
            depth += 1
        elif ch == '}':
            depth -= 1
            if depth == 0:
                return src[start: i + 1], i + 1
        # Skip string literals so braces inside them don't count
        elif ch == '"':
            i += 1
            while i < len(src):
                if src[i] == '\\':
                    i += 1
                elif src[i] == '"':
                    break
                i += 1
        elif ch == "'":
            i += 1
            while i < len(src):
                if src[i] == '\\':
                    i += 1
                elif src[i] == "'":
                    break
                i += 1
        i += 1

    return src[start:], len(src)


# ─── Class-level extraction ───────────────────────────────────────────────────

_CLASS_RE = re.compile(
    r'namespace\s+([\w.]+)',
    re.MULTILINE,
)
_CLASS_DECL_RE = re.compile(
    r'public\s+(?:partial\s+)?class\s+(\w+)'
    r'(?:\s*:\s*([\w.<>,\s]+))?',
    re.MULTILINE,
)


def _parse_class_info(src: str) -> dict:
    ns_m    = _CLASS_RE.search(src)
    cls_m   = _CLASS_DECL_RE.search(src)
    ns      = ns_m.group(1) if ns_m else ''
    name    = cls_m.group(1) if cls_m else ''
    bases   = [b.strip() for b in cls_m.group(2).split(',')] if (cls_m and cls_m.group(2)) else []
    base    = bases[0] if bases else ''
    return {'namespace': ns, 'class_name': name, 'base_class': base, 'interfaces': bases[1:]}


# ─── Method scanner ───────────────────────────────────────────────────────────

# Matches:  [access] [static] [async] ReturnType MethodName([params])
_METHOD_RE = re.compile(
    r'(protected|private|public|internal|override)'
    r'(?:\s+(?:static|virtual|override|async|sealed))*'
    r'\s+([\w<>\[\]?.,\s]+?)'          # return type
    r'\s+(\w+)'                        # method name
    r'\s*\(([^)]*)\)'                  # parameter list
    r'\s*(?:where[^{]+)?'             # optional generic constraint
    r'\s*\{',
    re.MULTILINE,
)


def _scan_methods(src: str) -> list[dict]:
    """Return list of {access, return_type, name, params_raw, body, body_start}."""
    methods: list[dict] = []
    for m in _METHOD_RE.finditer(src):
        body_start = src.rfind('{', m.start(), m.end())
        body, body_end = _extract_body(src, body_start)
        methods.append({
            'access':      m.group(1),
            'return_type': m.group(2).strip(),
            'name':        m.group(3),
            'params_raw':  m.group(4).strip(),
            'body':        body,
            '_body_start': body_start,
            '_body_end':   body_end,
        })
    return methods


# ─── Body analysis ────────────────────────────────────────────────────────────

# Session["Key"]  or  Session["Key"].ToString()
_SESSION_READ_RE  = re.compile(r'Session\["([^"]+)"\]')
# Session["Key"] = expr ;
_SESSION_WRITE_RE = re.compile(
    r'Session\["([^"]+)"\]\s*=\s*([^;]+);'
)

# controlId.LS_DataValue  or  controlId.LS_DataValue = expr
_CTRL_READ_RE  = re.compile(
    r'(\w+)\.(LS_\w+|LM_\w+|LSDataSource|LS_SelectedDataKey)\b'
    r'(?!\s*=(?!=))'  # not assignment
)
_CTRL_WRITE_RE = re.compile(
    r'(\w+)\.(LS_\w+|LM_\w+|LSDataSource|DataSource|DataBind)\s*=\s*([^;]+);'
)

# ClsXxx.MethodName(args)
_BIZ_CALL_RE = re.compile(
    r'(Cls\w+)\s*\.\s*(\w+)\s*\(([^;]*?)\)',
    re.DOTALL,
)

# obj.bIsNew  (record-new check)
_BISNEW_RE = re.compile(r'(\w+)\.bIsNew\b')

# DataBind()  or  BindGrid() style calls
_DATABIND_RE = re.compile(r'(\w+)\s*\.\s*DataBind\s*\(\)')

# DataTable / DataSet assignments from BIZ
_DT_ASSIGN_RE = re.compile(
    r'(?:DataTable|DataSet)\s+(\w+)\s*=\s*(Cls\w+\s*\.\s*\w+\s*\([^;]*?\))\s*;',
    re.DOTALL,
)

# Leadsoft grid RowClick handler pattern  e.g. "selectRecord"
_ROW_CLICK_HANDLER_RE = re.compile(r'RowClick\s*=\s*"(\w+)"', re.IGNORECASE)


def _analyse_body(body: str, method_name: str) -> dict:
    """Extract all significant patterns from a method body."""

    session_reads: list[dict] = []
    for m in _SESSION_READ_RE.finditer(body):
        # Check if it's an assignment target (write) or read
        before = body[:m.start()].rstrip()
        if before and before[-1] == '=':
            continue
        session_reads.append({'key': m.group(1), 'in_method': method_name})

    session_writes: list[dict] = []
    for m in _SESSION_WRITE_RE.finditer(body):
        session_writes.append({
            'key':        m.group(1),
            'value_expr': m.group(2).strip(),
            'in_method':  method_name,
        })

    control_reads: list[dict] = []
    for m in _CTRL_READ_RE.finditer(body):
        control_reads.append({
            'control_id': m.group(1),
            'property':   m.group(2),
            'in_method':  method_name,
        })

    control_writes: list[dict] = []
    for m in _CTRL_WRITE_RE.finditer(body):
        control_writes.append({
            'control_id': m.group(1),
            'property':   m.group(2),
            'value_expr': m.group(3).strip(),
            'in_method':  method_name,
        })

    biz_calls: list[dict] = []
    for m in _BIZ_CALL_RE.finditer(body):
        biz_calls.append({
            'class':     m.group(1),
            'method':    m.group(2),
            'args_raw':  re.sub(r'\s+', ' ', m.group(3)).strip(),
            'in_method': method_name,
        })

    dt_assigns: list[dict] = []
    for m in _DT_ASSIGN_RE.finditer(body):
        dt_assigns.append({
            'variable':   m.group(1),
            'source_call': m.group(2).strip(),
            'in_method':  method_name,
        })

    biz_new_vars: list[str] = list(dict.fromkeys(
        m.group(1) for m in _BISNEW_RE.finditer(body)
    ))

    is_postback_guarded = 'IsPostBack' in body or 'isPostBack' in body

    return {
        'session_reads':       session_reads,
        'session_writes':      session_writes,
        'control_reads':       control_reads,
        'control_writes':      control_writes,
        'biz_calls':           biz_calls,
        'dt_assignments':      dt_assigns,
        'biz_new_vars':        biz_new_vars,
        'is_postback_guarded': is_postback_guarded,
    }


# ─── Method categorization ────────────────────────────────────────────────────

# Common event-handler name patterns in .NET Web Forms
_PAGE_LOAD_RE      = re.compile(r'^Page_Load$')
_PAGE_PRERENDER_RE = re.compile(r'^Page_PreRender$')
_CLICK_HANDLER_RE  = re.compile(r'.+_Click$')
_CHANGED_HANDLER_RE = re.compile(r'.+_(TextChanged|SelectedIndexChanged|CheckedChanged)$')
_ROW_HANDLER_RE    = re.compile(r'.+_(RowCommand|RowClick|RowDataBound|RowCreated|PageIndexChanging|Sorting)$')


def _categorize(method: dict) -> str:
    name = method['name']
    if _PAGE_LOAD_RE.match(name):
        return 'page_load'
    if _PAGE_PRERENDER_RE.match(name):
        return 'page_prerender'
    if _CLICK_HANDLER_RE.match(name):
        return 'click_handler'
    if _CHANGED_HANDLER_RE.match(name):
        return 'changed_handler'
    if _ROW_HANDLER_RE.match(name):
        return 'row_handler'
    if method['access'] in ('protected', 'public') and 'EventArgs' in method['params_raw']:
        return 'event_handler'
    return 'helper'


def _parse_params(raw: str) -> list[dict]:
    """Parse 'Type name, Type name' into list of {type, name}."""
    if not raw.strip():
        return []
    params = []
    for part in raw.split(','):
        part = part.strip()
        tokens = part.rsplit(None, 1)
        if len(tokens) == 2:
            params.append({'type': tokens[0].strip(), 'name': tokens[1].strip()})
        elif tokens:
            params.append({'type': '', 'name': tokens[0].strip()})
    return params


# ─── AutoPostBack event → handler link resolver ──────────────────────────────

def _resolve_event_trigger(handler_name: str, asp_parsed: dict | None) -> dict:
    """
    If the aspx parse result is available, link back to the control that fires this handler.
    Returns {control_id, event_type} or empty dict.
    """
    if not asp_parsed:
        return {}
    for ctrl in asp_parsed.get('leadsoft_controls', []) + asp_parsed.get('asp_controls', []):
        for ev_name, ev_handler in ctrl.get('events', {}).items():
            if ev_handler == handler_name:
                return {
                    'trigger_control_id': ctrl['id'],
                    'trigger_event':      ev_name,
                    'autopostback':       ctrl.get('events', {}).get('AutoPostBack', 'False'),
                }
    return {}


# ─── Public API ───────────────────────────────────────────────────────────────

def parse(cs_path: str, aspx_parsed: dict | None = None) -> dict:
    """
    Parse a .aspx.cs code-behind file.

    Args:
        cs_path:     Path to the .aspx.cs file.
        aspx_parsed: Optional output from aspx_parser.parse() for the matching
                     .aspx file; used to resolve AutoPostBack trigger links.

    Returns a JSON-serialisable dict with keys:
        file, class_info, page_load, event_handlers, helper_methods,
        session_summary, biz_call_summary.
    """
    path = Path(cs_path)
    raw  = path.read_text(encoding='utf-8', errors='ignore')
    src  = _strip_comments(raw)

    class_info = _parse_class_info(src)
    raw_methods = _scan_methods(src)

    page_load_entry: dict   = {}
    event_handlers:  list   = []
    helper_methods:  list   = []

    # Aggregate session + biz across all methods
    all_session_reads:  list = []
    all_session_writes: list = []
    all_biz_calls:      list = []

    for m in raw_methods:
        analysis = _analyse_body(m['body'], m['name'])
        category = _categorize(m)

        entry: dict[str, Any] = {
            'name':         m['name'],
            'category':     category,
            'access':       m['access'],
            'return_type':  m['return_type'],
            'parameters':   _parse_params(m['params_raw']),
            **analysis,
        }

        # Add trigger link for event handlers
        if category in ('click_handler', 'changed_handler', 'row_handler', 'event_handler'):
            entry['trigger'] = _resolve_event_trigger(m['name'], aspx_parsed)

        all_session_reads.extend(analysis['session_reads'])
        all_session_writes.extend(analysis['session_writes'])
        all_biz_calls.extend(analysis['biz_calls'])

        if category == 'page_load':
            entry['is_postback_guarded'] = analysis['is_postback_guarded']
            page_load_entry = entry
        elif category in ('click_handler', 'changed_handler', 'row_handler', 'event_handler'):
            event_handlers.append(entry)
        else:
            helper_methods.append(entry)

    # Deduplicate session key summaries
    session_keys_read  = list(dict.fromkeys(r['key'] for r in all_session_reads))
    session_keys_write = list(dict.fromkeys(w['key'] for w in all_session_writes))
    biz_classes_used   = list(dict.fromkeys(b['class'] for b in all_biz_calls))

    return {
        'file':           path.name,
        'class_info':     class_info,
        'page_load':      page_load_entry,
        'event_handlers': event_handlers,
        'helper_methods': helper_methods,
        'session_summary': {
            'keys_read':  session_keys_read,
            'keys_write': session_keys_write,
            'all_reads':  all_session_reads,
            'all_writes': all_session_writes,
        },
        'biz_call_summary': {
            'classes_used': biz_classes_used,
            'all_calls':    all_biz_calls,
        },
        'summary': {
            'total_methods':    len(raw_methods),
            'event_handlers':   len(event_handlers),
            'helper_methods':   len(helper_methods),
            'session_keys':     len(set(session_keys_read + session_keys_write)),
            'biz_calls':        len(all_biz_calls),
        },
    }


# ─── CLI ─────────────────────────────────────────────────────────────────────

def main() -> None:
    if len(sys.argv) < 2:
        print('Usage: codebehind_parser.py <Page.aspx.cs> [aspx_parse.json] [output.json]')
        sys.exit(1)

    aspx_data = None
    if len(sys.argv) >= 3 and sys.argv[2].endswith('.json'):
        with open(sys.argv[2], encoding='utf-8') as f:
            aspx_data = json.load(f)

    result   = parse(sys.argv[1], aspx_data)
    out_path = sys.argv[3] if len(sys.argv) > 3 else str(Path(sys.argv[1]).with_suffix('.cs.json'))

    with open(out_path, 'w', encoding='utf-8') as f:
        json.dump(result, f, indent=2, ensure_ascii=False)

    s = result['summary']
    print(f"Parsed : {result['file']}")
    print(f"  Class          : {result['class_info']['namespace']}.{result['class_info']['class_name']}")
    print(f"  Base class     : {result['class_info']['base_class']}")
    print(f"  Event handlers : {s['event_handlers']}")
    print(f"  Helper methods : {s['helper_methods']}")
    print(f"  Session keys   : {s['session_keys']}")
    print(f"  BIZ calls      : {s['biz_calls']}")
    print(f"  Output         : {out_path}")


if __name__ == '__main__':
    main()
