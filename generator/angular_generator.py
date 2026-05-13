#!/usr/bin/env python3
"""
Module 5: Angular Component Generator
Input : aspx_parser JSON + codebehind_parser JSON + mapping_registry.yaml
Output: Angular 20 standalone component (.component.ts + .component.html)

The generated code is a scaffold, not production-ready. It flags manual
review items with TODO comments where human judgement is required.
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path
from typing import Any


# ─── Registry loader ──────────────────────────────────────────────────────────

def _parse_registry_minimal(text: str) -> dict:
    """
    Minimal YAML parser for mapping_registry.yaml.
    Extracts top-level Leadsoft keys and their direct scalar sub-keys:
      target_angular_selector, conversion_type, angular_import, angular_class
    """
    registry: dict = {}

    TOP_RE    = re.compile(r'^(Leadsoft_\w+)\s*:', re.MULTILINE)
    SCALAR_RE = re.compile(
        r'^\s{2}(target_angular_selector|conversion_type|angular_import|angular_class)'
        r'\s*:\s*"?([^"\n#]+?)"?\s*$',
        re.MULTILINE,
    )

    positions = [(m.group(1), m.start()) for m in TOP_RE.finditer(text)]
    for idx, (key, start) in enumerate(positions):
        end     = positions[idx + 1][1] if idx + 1 < len(positions) else len(text)
        section = text[start:end]
        entry: dict = {}
        for sm in SCALAR_RE.finditer(section):
            entry[sm.group(1)] = sm.group(2).strip().strip('"').strip("'")
        registry[key] = entry

    return registry


def _load_registry(registry_path: str) -> dict:
    """Load mapping_registry.yaml. Returns dict keyed by Leadsoft class name."""
    text = Path(registry_path).read_text(encoding='utf-8', errors='ignore')
    try:
        import yaml  # type: ignore
        raw = yaml.safe_load(text)
        return {
            k: {
                'target_angular_selector': v.get('target_angular_selector', ''),
                'conversion_type':         v.get('conversion_type', 'component'),
                'angular_import':          v.get('angular_import', ''),
                'angular_class':           v.get('angular_class', ''),
            }
            for k, v in raw.items()
            if isinstance(v, dict)
        }
    except ImportError:
        return _parse_registry_minimal(text)


# ─── Utilities ────────────────────────────────────────────────────────────────

def _tag_class(tag: str) -> str:
    """'Leadsoft_UI:Leadsoft_TextBoxClass' → 'Leadsoft_TextBoxClass'"""
    return tag.split(':', 1)[1] if ':' in tag else tag


def _id_to_field(control_id: str) -> str:
    """Strip leading 'Ls', lowercase first character: LsSelStatus → selStatus"""
    name = control_id[2:] if control_id.startswith('Ls') else control_id
    return name[0].lower() + name[1:] if name else name


def _to_kebab(name: str) -> str:
    """ProjectInfoComponent → project-info"""
    name = re.sub(r'Component$', '', name)
    return re.sub(r'(?<!^)(?=[A-Z])', '-', name).lower()


def _derive_method_name(cs_handler: str) -> str:
    """
    LstxtId_TextChanged → lstxtIdTextChanged
    btnOK_Click         → btnOKClick
    selectRecord        → selectRecord
    """
    if not cs_handler:
        return ''
    parts = re.split(r'[_\s]+', cs_handler)
    first = parts[0]
    result = (first[0].lower() + first[1:]) if first else ''
    for p in parts[1:]:
        result += (p[0].upper() + p[1:]) if p else ''
    return result


# ─── Control classification ───────────────────────────────────────────────────

# Attribute keys that map directly to Angular inputs
_ATTR_RENDERERS: dict[str, Any] = {
    'LS_FieldLabel':           lambda v: f'[label]="\'{v}\'"',
    'LS_CommonToolTip':        lambda v: f'[tooltip]="\'{v}\'"',
    'LS_DefaultDisplayString': lambda v: f'[placeholder]="\'{v}\'"',
    'LS_CurrencyScale':        lambda v: f'[decimalPlaces]="{v}"',
    'LS_MAX_Value':            lambda v: f'[maxAmt]="{v}"',
    'LS_MIN_Value':            lambda v: f'[minAmt]="{v}"',
    'LS_MinYear':              lambda v: f'[minYear]="{v}"',
    'LS_MaxYear':              lambda v: f'[maxYear]="{v}"',
}

# ASPX event attribute → Angular output event
_ASPX_TO_ANGULAR_EVENT: dict[str, str] = {
    'OnTextChanged':           '(valueChanged)',
    'OnSelectedIndexChanged':  '(onSelect)',
    'CheckedChanged':          '(onSwitchChanged)',
    'OnCheckedChanged':        '(onSwitchChanged)',
    'OnClick':                 '(onClick)',
    'RowClick':                '(rowClick)',
    'RowDoubleClick':          '(rowDoubleClick)',
}


def _classify_controls(leadsoft_controls: list, registry: dict) -> dict:
    """
    Splits controls into groups by conversion_type from the registry.
    Returns: {form_fields, signals, navbar, grids, panel, manual}
    """
    result: dict = {
        'form_fields': [],
        'signals':     [],
        'navbar':      [],
        'grids':       [],
        'panel':       [],
        'manual':      [],
    }

    for ctrl in leadsoft_controls:
        tag     = ctrl.get('tag', '')
        cls     = ctrl.get('leadsoft_class', '') or _tag_class(tag)
        attrs   = ctrl.get('attributes', ctrl.get('attrs', {}))
        events  = ctrl.get('events', {})
        ctrl_id = ctrl.get('id', attrs.get('ID', ''))
        field   = _id_to_field(ctrl_id) if ctrl_id else ''

        mapping = registry.get(cls)
        if not mapping:
            result['manual'].append({
                'id': ctrl_id, 'tag': tag, 'attrs': attrs,
                'reason': 'no registry entry',
            })
            continue

        conv_type = mapping.get('conversion_type', 'component')
        selector  = mapping.get('target_angular_selector', '')

        mandatory  = attrs.get('LS_Mandatory', '').upper() == 'MANDATORY'
        is_key     = attrs.get('LS_IsKeyField', '').upper() == 'TRUE'
        try:
            readonly = int(attrs.get('LS_LockLevel', '0')) > 0
        except ValueError:
            readonly = False

        if conv_type == 'signal':
            result['signals'].append({
                'id':             ctrl_id,
                'signal_name':    field,
                'initial_value':  attrs.get('LS_DefaultValue', attrs.get('LS_DataValue', '')),
                'ts_type':        'string',
            })

        elif conv_type == 'navbar':
            result['navbar'].append({'id': ctrl_id, 'attrs': attrs})

        elif conv_type == 'panel':
            result['panel'].append({'id': ctrl_id, 'tag': tag, 'attrs': attrs})

        elif 'grid' in selector.lower() or 'Grid' in cls:
            result['grids'].append({
                'id':       ctrl_id,
                'field':    field,
                'selector': selector or 'generic-data-grid',
                'attrs':    attrs,
                'events':   events,
            })

        elif conv_type in ('component', 'native'):
            result['form_fields'].append({
                'id':             ctrl_id,
                'field_name':     field,
                'tag_class':      cls,
                'selector':       selector,
                'conversion_type': conv_type,
                'attrs':          attrs,
                'events':         events,
                'mandatory':      mandatory,
                'is_key':         is_key,
                'readonly':       readonly,
            })

        else:
            result['manual'].append({
                'id': ctrl_id, 'tag': tag, 'attrs': attrs,
                'reason': f'conversion_type={conv_type}',
            })

    return result


def _classify_asp_controls(asp_controls: list) -> list:
    """Extract <asp:Button> controls."""
    buttons = []
    for ctrl in asp_controls:
        if 'button' not in ctrl.get('tag', '').lower():
            continue
        attrs    = ctrl.get('attributes', ctrl.get('attrs', {}))
        events   = ctrl.get('events', {})
        ctrl_id  = ctrl.get('id', attrs.get('ID', ''))
        on_click = events.get('OnClick', '')
        buttons.append({
            'id':     ctrl_id,
            'text':   attrs.get('Text', ctrl_id),
            'method': _derive_method_name(on_click) if on_click else '',
        })
    return buttons


# ─── Event mapping ────────────────────────────────────────────────────────────

def _map_events(codebehind_data: dict) -> dict:
    """
    Returns:
      {
        'public':  {angular_method: {cs_method, biz_calls, control_reads, control_writes}},
        'private': {angular_method: {cs_method, biz_calls, control_writes}},
      }
    """
    public: dict = {}
    for h in codebehind_data.get('event_handlers', []):
        cs_name = h.get('name', h.get('method_name', ''))
        public[_derive_method_name(cs_name)] = {
            'cs_method':      cs_name,
            'biz_calls':      h.get('biz_calls', []),
            'control_reads':  h.get('control_reads', []),
            'control_writes': h.get('control_writes', []),
        }

    private: dict = {}
    for h in codebehind_data.get('helper_methods', []):
        cs_name = h.get('name', h.get('method_name', ''))
        ang_name = cs_name[0].lower() + cs_name[1:] if cs_name else ''
        private[ang_name] = {
            'cs_method':      cs_name,
            'biz_calls':      h.get('biz_calls', []),
            'control_writes': h.get('control_writes', []),
        }

    return {'public': public, 'private': private}


# ─── Component name ───────────────────────────────────────────────────────────

def _build_component_name(aspx_data: dict, codebehind_data: dict) -> tuple[str, str]:
    """Returns (ComponentClassName, css-selector)."""
    cs_class = codebehind_data.get('class_info', {}).get('class_name', '')
    base = cs_class.removesuffix('UI') if cs_class else Path(aspx_data.get('file', 'Unknown')).stem.replace('UI', '')
    component_name = base + 'Component'
    selector       = 'app-' + _to_kebab(base)
    return component_name, selector


# ─── HTML renderers ───────────────────────────────────────────────────────────

def _render_control_html(ctrl: dict, indent: str = '  ') -> str:
    """Render a single Leadsoft form-field control to Angular HTML."""
    selector  = ctrl['selector']
    field     = ctrl['field_name']
    attrs     = ctrl['attrs']
    events    = ctrl['events']
    is_key    = ctrl['is_key']
    readonly  = ctrl['readonly']
    conv_type = ctrl['conversion_type']

    if conv_type == 'native':
        label = attrs.get('LS_FieldLabel', field)
        return (
            f"{indent}<!-- TODO: manual — {ctrl['tag_class']} has no microfont-poc component -->\n"
            f"{indent}<label>{label}</label>\n"
            f"{indent}<input type=\"radio\" [formGroup]=\"form\" [controlName]=\"'{field}'\">"
        )

    i = indent
    lines = [f"{i}<{selector}"]
    lines.append(f"{i}  [frmGroup]=\"form\"")
    lines.append(f"{i}  [controlName]=\"'{field}'\"")

    if is_key:
        lines.append(f"{i}  [isReadonly]=\"!isNew()\"")
    elif readonly:
        lines.append(f"{i}  [isReadonly]=\"true\"")
    else:
        lines.append(f"{i}  [isReadonly]=\"isViewMode()\"")

    for attr_key, renderer in _ATTR_RENDERERS.items():
        val = attrs.get(attr_key)
        if val:
            lines.append(f"{i}  {renderer(val)}")

    for ev_key, ng_event in _ASPX_TO_ANGULAR_EVENT.items():
        handler = events.get(ev_key)
        if handler:
            lines.append(f"{i}  {ng_event}=\"{_derive_method_name(handler)}($event)\"")

    lines.append(f"{i}>")
    lines.append(f"{i}</{selector}>")
    return '\n'.join(lines)


def _render_grid_html(grid: dict, grid_columns: dict, indent: str = '') -> str:
    """Render generic-data-grid."""
    ctrl_id  = grid['id']
    field    = grid['field']
    selector = grid['selector']
    events   = grid['events']
    cols     = grid_columns.get(ctrl_id, [])

    i = indent
    lines = [f"{i}<{selector}"]
    lines.append(f"{i}  [data]=\"{field}Data()\"")

    if cols:
        lines.append(f"{i}  [columns]=\"{field}Columns\"")

    for ev_key, ng_event in _ASPX_TO_ANGULAR_EVENT.items():
        handler = events.get(ev_key)
        if handler:
            lines.append(f"{i}  {ng_event}=\"{_derive_method_name(handler)}($event)\"")

    lines.append(f"{i}>")
    lines.append(f"{i}</{selector}>")
    return '\n'.join(lines)


def _render_button_html(btn: dict, indent: str = '  ') -> str:
    text   = btn.get('text', 'OK')
    method = btn.get('method', '')
    click  = f' (click)="{method}()"' if method else ' <!-- TODO: wire click -->'
    return f"{indent}<button type=\"button\"{click}>{text}</button>"


# ─── HTML file renderer ───────────────────────────────────────────────────────

def _render_html(
    classified:      dict,
    buttons:         list,
    grid_columns:    dict,
    codebehind_data: dict,
    page_title:      str = '',
) -> str:
    form_fields = classified['form_fields']
    signals     = classified['signals']
    navbar      = classified['navbar']
    grids       = classified['grids']
    manual      = classified['manual']

    lines: list[str] = []

    if page_title:
        lines.append(f'<!-- Page: {page_title} -->')
        lines.append('')

    # Navbar
    if navbar:
        nav_attrs = navbar[0].get('attrs', navbar[0].get('attributes', {}))
        lines.append('<!-- ── Navbar actions (register in app navbar template) ──────────────── -->')
        if nav_attrs.get('ADD', '').lower() == 'true':
            lines.append('<app-save></app-save>')
        if nav_attrs.get('EDIT', '').lower() == 'true':
            lines.append('<app-update></app-update>')
        if nav_attrs.get('DELETE', '').lower() == 'true':
            lines.append('<app-delete></app-delete>')
        if nav_attrs.get('VIEW', '').lower() == 'true':
            lines.append('<app-view></app-view>')
        lines.append('')

    # Form
    lines.append('<form [formGroup]="form">')
    lines.append('')

    if form_fields:
        lines.append('  <!-- ── Form fields ────────────────────────────────────────────────── -->')
        lines.append('')

    for ctrl in form_fields:
        lines.append(_render_control_html(ctrl, indent='  '))
        lines.append('')

    if signals:
        lines.append('  <!-- ── Angular signals (replace hidden ViewState fields) ────────────── -->')
        for sg in signals:
            iv = sg['initial_value'] or ''
            lines.append(f"  <!-- {sg['signal_name']} = signal<string>('{iv}') — see component class -->")
        lines.append('')

    if buttons:
        lines.append('  <!-- ── Action buttons ─────────────────────────────────────────────── -->')
        for btn in buttons:
            lines.append(_render_button_html(btn, indent='  '))
        lines.append('')

    lines.append('</form>')
    lines.append('')

    if grids:
        lines.append('<!-- ── Data grid(s) ──────────────────────────────────────────────────── -->')
        for g in grids:
            lines.append(_render_grid_html(g, grid_columns, indent=''))
            lines.append('')

    if manual:
        lines.append('<!-- ── TODO: manual review ───────────────────────────────────────────── -->')
        for m in manual:
            lines.append(f"<!-- TODO: {m['id']} ({m.get('tag', '')}) — {m.get('reason', '')} -->")

    return '\n'.join(lines)


# ─── TS file renderer ─────────────────────────────────────────────────────────

def _render_ts(
    component_name:  str,
    selector:        str,
    classified:      dict,
    buttons:         list,
    event_map:       dict,
    codebehind_data: dict,
    grid_columns:    dict,
) -> str:
    form_fields = classified['form_fields']
    signals     = classified['signals']
    grids       = classified['grids']
    manual      = classified['manual']

    session_keys = codebehind_data.get('session_summary', {}).get('keys_read', [])
    page_load    = codebehind_data.get('page_load') or {}
    pl_biz       = page_load.get('biz_calls', [])
    pub_methods  = event_map.get('public', {})
    priv_methods = event_map.get('private', {})

    has_new      = any(f['is_key'] for f in form_fields)

    # Collect unique microfont selectors for import hints
    selectors = sorted({
        f['selector'] for f in form_fields if f['selector'] and f['conversion_type'] == 'component'
    } | {g['selector'] for g in grids if g['selector']})

    kebab = _to_kebab(component_name)

    L: list[str] = []

    # ── Imports ──────────────────────────────────────────────────────────────
    L.append("import { Component, signal, inject, OnInit } from '@angular/core';")
    L.append("import { FormBuilder, ReactiveFormsModule, Validators } from '@angular/forms';")
    L.append("import { HttpClient } from '@angular/common/http';")
    L.append("import { CommonModule } from '@angular/common';")
    if selectors:
        L.append('// TODO: import microfont-poc components — replace ??? with actual class names:')
        for sel in selectors:
            L.append(f"// import {{ ??? }} from 'path/to/{sel}';")
    L.append('')

    # ── Decorator ────────────────────────────────────────────────────────────
    L.append('@Component({')
    L.append(f"  selector: '{selector}',")
    L.append("  standalone: true,")
    L.append("  imports: [")
    L.append("    ReactiveFormsModule,")
    L.append("    CommonModule,")
    if selectors:
        L.append("    // TODO: add imported microfont-poc component classes here")
    L.append("  ],")
    L.append(f"  templateUrl: './{kebab}.component.html',")
    L.append(f"  styleUrls: ['./{kebab}.component.scss'],")
    L.append('})')
    L.append(f'export class {component_name} implements OnInit {{')
    L.append('')

    # ── DI ───────────────────────────────────────────────────────────────────
    L.append("  private readonly fb   = inject(FormBuilder);")
    L.append("  private readonly http = inject(HttpClient);")
    if session_keys:
        keys_str = "', '".join(session_keys)
        L.append(f"  // TODO: Session['{keys_str}'] -> inject from JWT / request headers")
    L.append('')

    # ── Signals ───────────────────────────────────────────────────────────────
    L.append("  // ── State signals ─────────────────────────────────────────────────────")
    if has_new:
        L.append("  isNew      = signal<boolean>(true);")
    L.append("  isViewMode = signal<boolean>(false);")
    for sg in signals:
        iv = f"'{sg['initial_value']}'" if sg['initial_value'] else "''"
        L.append(f"  {sg['signal_name']} = signal<string>({iv});")
    L.append('')

    # ── Grid signals ──────────────────────────────────────────────────────────
    if grids:
        L.append("  // ── Grid data ────────────────────────────────────────────────────────")
        for g in grids:
            field = g['field']
            L.append(f"  {field}Data = signal<any[]>([]);")
            cols = grid_columns.get(g['id'], [])
            visible = [c for c in cols if c.get('visible', c.get('Visible', True)) is not False
                       and str(c.get('visible', c.get('Visible', 'true'))).lower() != 'false']
            if visible:
                col_list = json.dumps(
                    [{'field': c.get('data_field', c.get('DataField', '')),
                      'header': c.get('header_text', c.get('HeaderText', ''))}
                     for c in visible],
                )
                L.append(f"  {field}Columns = {col_list};")
        L.append('')

    # ── FormGroup ─────────────────────────────────────────────────────────────
    L.append("  // ── Reactive form ────────────────────────────────────────────────────")
    L.append("  form = this.fb.group({")
    for f in form_fields:
        validators = ['Validators.required'] if f['mandatory'] else []
        iv = "'[AUTO]'" if f['is_key'] else "''"
        v_str = f", [{', '.join(validators)}]" if validators else ''
        L.append(f"    {f['field_name']}: [{iv}{v_str}],")
    if not form_fields:
        L.append("    // TODO: add form controls")
    L.append("  });")
    L.append('')

    # ── ngOnInit ──────────────────────────────────────────────────────────────
    L.append("  ngOnInit(): void {")
    L.append("    // TODO: load dropdown options, bind grid, etc.")
    for bc in pl_biz:
        L.append(f"    // TODO: was Page_Load -> {bc.get('class', bc.get('class_name',''))}.{bc.get('method', bc.get('method_name',''))}()")
    L.append("  }")
    L.append('')

    # ── Public event handlers ─────────────────────────────────────────────────
    if pub_methods:
        L.append("  // ── Event handlers ───────────────────────────────────────────────────")
        for ang_name, info in pub_methods.items():
            biz = info.get('biz_calls', [])
            biz_calls_str = ', '.join(
                b.get('class', b.get('class_name', '')) + '.' + b.get('method', b.get('method_name', '')) + '()'
                for b in biz[:3]
            )
            biz_hint = f"  // calls: {biz_calls_str}" if biz else ''
            L.append(f"  {ang_name}(event?: any): void {{{biz_hint}")
            L.append(f"    // TODO: implement -- was C# {info['cs_method']}()")
            L.append("  }")
            L.append('')

    # ── Private helpers ───────────────────────────────────────────────────────
    if priv_methods:
        L.append("  // ── Private helpers ──────────────────────────────────────────────────")
        for ang_name, info in priv_methods.items():
            biz = info.get('biz_calls', [])
            biz_calls_str = ', '.join(
                b.get('class', b.get('class_name', '')) + '.' + b.get('method', b.get('method_name', '')) + '()'
                for b in biz[:3]
            )
            biz_hint = (
                f"  // calls: {biz_calls_str}"
                if biz else ''
            )
            L.append(f"  private {ang_name}(): void {{{biz_hint}")
            L.append(f"    // TODO: implement -- was C# {info['cs_method']}()")
            L.append("  }")
            L.append('')

    # ── setMode utility ───────────────────────────────────────────────────────
    L.append("  private setMode(mode: 'NEW' | 'EDIT' | 'VIEW'): void {")
    if has_new:
        L.append("    this.isNew.set(mode === 'NEW');")
    L.append("    this.isViewMode.set(mode === 'VIEW');")
    L.append("  }")
    L.append('')

    L.append("}")

    return '\n'.join(L)


# ─── Public API ───────────────────────────────────────────────────────────────

def generate(
    aspx_data:       dict,
    codebehind_data: dict,
    registry_path:   str,
    biz_data:        dict | None = None,
) -> dict:
    """
    Generate Angular 20 standalone component from parsed source data.

    Returns:
        component_name, selector, ts_file, html_file,
        manual_review_items, summary
    """
    registry = _load_registry(registry_path)

    leadsoft_controls = aspx_data.get('leadsoft_controls', [])
    asp_controls      = aspx_data.get('asp_controls', [])
    grid_columns      = aspx_data.get('grid_columns', {})
    page_title        = aspx_data.get('page_directive', {}).get('Title', '')

    classified = _classify_controls(leadsoft_controls, registry)
    buttons    = _classify_asp_controls(asp_controls)
    event_map  = _map_events(codebehind_data)

    component_name, selector = _build_component_name(aspx_data, codebehind_data)

    ts_content   = _render_ts(
        component_name, selector, classified, buttons,
        event_map, codebehind_data, grid_columns,
    )
    html_content = _render_html(
        classified, buttons, grid_columns, codebehind_data, page_title,
    )

    s = classified
    return {
        'component_name':      component_name,
        'selector':            selector,
        'ts_file':             ts_content,
        'html_file':           html_content,
        'manual_review_items': s['manual'],
        'summary': {
            'form_fields':     len(s['form_fields']),
            'signals':         len(s['signals']),
            'grids':           len(s['grids']),
            'buttons':         len(buttons),
            'manual_review':   len(s['manual']),
            'event_handlers':  len(event_map.get('public', {})),
            'private_helpers': len(event_map.get('private', {})),
        },
    }


# ─── CLI ──────────────────────────────────────────────────────────────────────

def main() -> None:
    if len(sys.argv) < 4:
        print('Usage: angular_generator.py <aspx.json> <codebehind.json> <registry.yaml> [output_dir]')
        sys.exit(1)

    aspx_data       = json.loads(Path(sys.argv[1]).read_text(encoding='utf-8'))
    codebehind_data = json.loads(Path(sys.argv[2]).read_text(encoding='utf-8'))
    registry_path   = sys.argv[3]
    output_dir      = Path(sys.argv[4]) if len(sys.argv) > 4 else Path('.')

    result         = generate(aspx_data, codebehind_data, registry_path)
    component_name = result['component_name']
    kebab_name     = _to_kebab(component_name)

    output_dir.mkdir(parents=True, exist_ok=True)
    ts_path   = output_dir / f'{kebab_name}.component.ts'
    html_path = output_dir / f'{kebab_name}.component.html'
    ts_path.write_text(result['ts_file'],   encoding='utf-8')
    html_path.write_text(result['html_file'], encoding='utf-8')

    s = result['summary']
    print(f"Generated : {component_name}")
    print(f"  Selector       : {result['selector']}")
    print(f"  Form fields    : {s['form_fields']}")
    print(f"  Signals        : {s['signals']}")
    print(f"  Grids          : {s['grids']}")
    print(f"  Buttons        : {s['buttons']}")
    print(f"  Event handlers : {s['event_handlers']} public / {s['private_helpers']} private")
    print(f"  Manual review  : {s['manual_review']} items")
    print(f"  TS   -> {ts_path}")
    print(f"  HTML -> {html_path}")

    if result['manual_review_items']:
        print("\nManual review items:")
        for item in result['manual_review_items']:
            print(f"  - {item['id']} ({item.get('tag', '')}) — {item.get('reason', '')}")


if __name__ == '__main__':
    main()
