#!/usr/bin/env python3
"""
Module 2: ASPX Markup Parser
Input : .aspx file
Output: JSON with page metadata, all Leadsoft_UI:* and asp:* controls,
        their attributes + events, grid column definitions, and layout hierarchy.

Design: Regex-based (not HTMLParser) to preserve case on attribute names
        like LS_FieldLabel, LS_Mandatory, etc.
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path
from typing import Any


# ─── Attribute parsing ────────────────────────────────────────────────────────

# Matches:  attrName="value"  |  attrName='value'  |  attrName=barevalue
_ATTR_RE = re.compile(
    r'([\w:._-]+)'                            # attribute name  (preserves case)
    r'\s*=\s*'
    r'(?:"([^"]*?)"|\'([^\']*?)\'|([^\s>/\'\"]+))',
    re.DOTALL,
)

# These attribute names (lower) belong in the events bucket
_EVENT_NAMES: set[str] = {
    'autopostback', 'onclick', 'onchange', 'ontextchanged',
    'onselectedindexchanged', 'oncheckedchanged', 'onrowcommand',
    'onpageindexchanging', 'onsorting', 'onsortcommand',
    'onrowdatabound', 'onrowcreated', 'onrowclick', 'ondoubleclick',
    'onrowdoubleclick', 'rowclick', 'rowdoubleclick', 'rowmouseover',
    'rowmouseout',
}


def _parse_attrs(raw: str) -> tuple[dict[str, str], dict[str, str]]:
    """Split a raw attribute string into (regular_attrs, events)."""
    attrs: dict[str, str] = {}
    events: dict[str, str] = {}
    for m in _ATTR_RE.finditer(raw):
        name  = m.group(1)
        value = next(v for v in (m.group(2), m.group(3), m.group(4)) if v is not None)
        key   = name.lower()
        if key in _EVENT_NAMES or (key.startswith('on') and key not in ('onclick',)):
            events[name] = value
        elif key in ('onclick', 'rowclick', 'rowdoubleclick', 'rowmouseover', 'rowmouseout'):
            events[name] = value
        else:
            attrs[name] = value
    return attrs, events


# ─── Directive parsing ────────────────────────────────────────────────────────

_PAGE_DIR_RE     = re.compile(r'<%@\s*Page\s+(.*?)%>',     re.DOTALL | re.IGNORECASE)
_REGISTER_DIR_RE = re.compile(r'<%@\s*Register\s+(.*?)%>', re.DOTALL | re.IGNORECASE)
_MASTER_DIR_RE   = re.compile(r'<%@\s*Master\s+(.*?)%>',   re.DOTALL | re.IGNORECASE)


def _parse_directives(src: str) -> tuple[dict, list[dict]]:
    """Extract <%@ Page %> and <%@ Register %> directives."""
    page_meta: dict[str, Any] = {}

    m = _PAGE_DIR_RE.search(src) or _MASTER_DIR_RE.search(src)
    if m:
        a, _ = _parse_attrs(m.group(1))
        page_meta = {
            'title':             a.get('Title', ''),
            'language':          a.get('Language', 'C#'),
            'master_page':       a.get('MasterPageFile', ''),
            'code_behind':       a.get('CodeBehind', ''),
            'inherits':          a.get('Inherits', ''),
            'auto_event_wireup': a.get('AutoEventWireup', 'true').lower() == 'true',
        }

    registers: list[dict] = []
    for m in _REGISTER_DIR_RE.finditer(src):
        a, _ = _parse_attrs(m.group(1))
        registers.append({
            'tag_prefix': a.get('TagPrefix', ''),
            'namespace':  a.get('Namespace', ''),
            'assembly':   a.get('Assembly', ''),
            'src':        a.get('Src', ''),
        })

    return page_meta, registers


# ─── Tag scanner ─────────────────────────────────────────────────────────────

# Matches open, self-closing, and close tags. Preserves original case.
_TAG_RE = re.compile(
    r'<(/?)([A-Za-z][\w]*(?::[A-Za-z][\w]*)?)(\s[^>]*)?(/)?>',
    re.DOTALL,
)

# Column-definition tags that live inside grid controls
_COLUMN_TAGS: frozenset[str] = frozenset({
    'asp:boundfield', 'asp:templatefield', 'asp:hyperlinkfield',
    'asp:buttonfield', 'asp:checkboxfield', 'asp:commandfield',
    'asp:imagefield',
})

# ASP.NET tags that act as structural containers (not real form controls)
_STRUCTURAL_ASP_TAGS: frozenset[str] = frozenset({
    'asp:content', 'asp:contentplaceholder', 'asp:updatepanel',
    'asp:updateprogress', 'asp:panel', 'asp:placeholder',
    'asp:multiview', 'asp:view', 'asp:wizard', 'asp:wizardstep',
    'asp:accordion', 'asp:accordionpane',
    'columns', 'fields', 'headerstyle', 'rowstyle',
    'alternatingrowstyle', 'footerstyle', 'selectedrowstyle',
    'emptydatatemplate', 'itemtemplate', 'edititemtemplate',
    'headertemplate', 'footertemplate', 'alternatingitemtemplate',
})

# Grid-like controls that own column definitions
_GRID_TAGS: frozenset[str] = frozenset({
    'leadsoft_ajaxgrid', 'leadsoft_grid', 'leadsoft_htmlgrid',
    'leadsoft_tableview', 'leadsoft_listwithitemsclass',
    'leadsoft_listwithlinksclass', 'leadsoft_listwithcheckboxclass',
    'asp:gridview', 'asp:listview', 'asp:datalist', 'asp:repeater',
    'asp:detailsview',
})


def _is_grid(tag_lower: str) -> bool:
    bare = tag_lower.split(':', 1)[-1].lower()
    return bare in _GRID_TAGS or tag_lower in _GRID_TAGS


def _find_ancestor_grid(stack: list[dict]) -> str:
    for node in reversed(stack):
        if _is_grid(node.get('tag', '').lower()):
            return node.get('id', '')
    return ''


def _build_controls(src: str) -> tuple[list[dict], dict, dict]:
    """
    Single-pass scan over the source.

    Returns:
        flat_controls  – ordered list of all Leadsoft/asp controls
        grid_columns   – {grid_id: [column_defs]}
        layout_tree    – nested dict representing the full page hierarchy
    """
    # Strip server-side comments and code-render blocks (preserve positions)
    src = re.sub(r'<%--.*?--%>', '', src, flags=re.DOTALL)
    src = re.sub(r'<%[^@=].*?%>', '', src, flags=re.DOTALL)

    flat_controls: list[dict] = []
    grid_columns:  dict[str, list] = {}

    root: dict = {'tag': '__root__', 'id': '', 'children': []}
    stack: list[dict] = [root]

    for m in _TAG_RE.finditer(src):
        is_close     = bool(m.group(1))
        tag_name     = m.group(2)
        raw_attrs    = m.group(3) or ''
        is_selfclose = bool(m.group(4))
        tag_lower    = tag_name.lower()

        # ── Closing tag ──────────────────────────────────────────────────
        if is_close:
            for i in range(len(stack) - 1, 0, -1):
                if stack[i].get('tag', '').lower() == tag_lower:
                    stack.pop(i)
                    break
            continue

        attrs, events = _parse_attrs(raw_attrs)
        ctrl_id = attrs.pop('ID', attrs.pop('id', ''))
        attrs.pop('runat', None)

        # ── Layout node (added to hierarchy regardless of category) ──────
        node: dict[str, Any] = {
            'tag':      tag_name,
            'id':       ctrl_id,
            'attrs':    attrs,
            'events':   events,
            'children': [],
        }
        if stack:
            stack[-1]['children'].append(node)

        # ── Classify ─────────────────────────────────────────────────────
        ns_prefix  = tag_name.split(':', 1)[0].lower() if ':' in tag_name else ''
        bare_class = tag_name.split(':', 1)[-1] if ':' in tag_name else tag_name

        is_leadsoft = ns_prefix == 'leadsoft_ui'
        is_asp_ctrl = (
            ns_prefix == 'asp'
            and tag_lower not in _STRUCTURAL_ASP_TAGS
            and tag_lower not in _COLUMN_TAGS
        )
        is_column = tag_lower in _COLUMN_TAGS

        # ── Grid column definitions ───────────────────────────────────────
        if is_column:
            parent_grid = _find_ancestor_grid(stack)
            if parent_grid:
                grid_columns.setdefault(parent_grid, []).append({
                    'type':        tag_name,
                    'data_field':  attrs.get('DataField', ''),
                    'header_text': attrs.get('HeaderText', attrs.get('HeaderText', '')),
                    'visible':     attrs.get('Visible', 'True').lower() != 'false',
                    'read_only':   attrs.get('ReadOnly', 'False').lower() == 'true',
                    'sort_expr':   attrs.get('SortExpression', ''),
                })

        # ── Flat control record ───────────────────────────────────────────
        if is_leadsoft or is_asp_ctrl:
            flat_controls.append({
                'id':             ctrl_id,
                'tag':            tag_name,
                'category':       'leadsoft' if is_leadsoft else 'asp',
                'leadsoft_class': bare_class if is_leadsoft else '',
                'asp_class':      bare_class if is_asp_ctrl else '',
                'attributes':     dict(attrs),
                'events':         dict(events),
                'layout_path':    [
                    (s.get('id') or s.get('tag', ''))
                    for s in stack[1:]       # skip __root__
                    if s.get('id') or s.get('tag', '').lower() not in ('columns', 'fields')
                ],
            })

        if not is_selfclose:
            stack.append(node)

    return flat_controls, grid_columns, root


# ─── Public API ───────────────────────────────────────────────────────────────

def parse(aspx_path: str) -> dict:
    """
    Parse an .aspx file.

    Returns a JSON-serialisable dict with keys:
      file, page_directive, register_directives,
      leadsoft_controls, asp_controls, grid_columns, layout_tree.
    """
    path = Path(aspx_path)
    src  = path.read_text(encoding='utf-8', errors='ignore')

    page_meta, registers     = _parse_directives(src)
    flat_controls, grid_cols, layout = _build_controls(src)

    leadsoft = [c for c in flat_controls if c['category'] == 'leadsoft']
    asp      = [c for c in flat_controls if c['category'] == 'asp']

    # Build a quick index: control_id → control (for downstream use)
    control_index = {c['id']: c for c in flat_controls if c['id']}

    return {
        'file':                path.name,
        'page_directive':      page_meta,
        'register_directives': registers,
        'leadsoft_controls':   leadsoft,
        'asp_controls':        asp,
        'control_index':       control_index,
        'grid_columns':        grid_cols,
        'layout_tree':         layout,
        'summary': {
            'total_controls':    len(flat_controls),
            'leadsoft_count':    len(leadsoft),
            'asp_count':         len(asp),
            'grid_count':        len(grid_cols),
            'total_grid_columns': sum(len(v) for v in grid_cols.values()),
        },
    }


# ─── CLI ─────────────────────────────────────────────────────────────────────

def main() -> None:
    if len(sys.argv) < 2:
        print('Usage: aspx_parser.py <Page.aspx> [output.json]')
        sys.exit(1)

    result   = parse(sys.argv[1])
    out_path = (
        sys.argv[2]
        if len(sys.argv) > 2
        else str(Path(sys.argv[1]).with_suffix('.aspx.json'))
    )

    with open(out_path, 'w', encoding='utf-8') as f:
        json.dump(result, f, indent=2, ensure_ascii=False)

    s = result['summary']
    print(f"Parsed : {result['file']}")
    print(f"  Leadsoft controls : {s['leadsoft_count']}")
    print(f"  ASP controls      : {s['asp_count']}")
    print(f"  Grids             : {s['grid_count']}  ({s['total_grid_columns']} column defs)")
    print(f"  Output            : {out_path}")


if __name__ == '__main__':
    main()
