#!/usr/bin/env python3
"""
Module 6: Spring Boot Generator
Input : biz_parser JSON (output of parse_biz())
Output: {ClassName}.java           — @Data Lombok DTO
        {ClassName}Controller.java — @RestController with REST endpoints
        {ClassName}Service.java    — @Service using SimpleJdbcCall

Stored procedure names and parameter directions are preserved exactly.
Session-derived params (USER_ID, BRANCH_ID) become @RequestHeader.
Output params (ParameterDirection.Output) are mapped back from the SP result.
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path


# ─── Naming conventions ───────────────────────────────────────────────────────

def _snake_to_camel(name: str) -> str:
    """PROJECT_INFO_NM → projectInfoNm"""
    parts = name.lower().split('_')
    return parts[0] + ''.join(p.capitalize() for p in parts[1:])


def _snake_to_pascal(name: str) -> str:
    """PROJECT_INFO_NM → ProjectInfoNm"""
    s = _snake_to_camel(name)
    return s[0].upper() + s[1:] if s else s


def _pascal_to_kebab(name: str) -> str:
    """ProjectInformation → project-information"""
    return re.sub(r'(?<!^)(?=[A-Z])', '-', name).lower()


def _sp_param_to_java(param_name: str) -> str:
    """
    pproject_id  → projectId   (snake_case SP param)
    pProjectId   → projectId   (camelCase C# param)
    pbranch_id   → branchId
    """
    name = param_name
    if re.match(r'^p[a-z_]', name):
        # snake_case SP param: strip 'p', then camelCase the rest
        return _snake_to_camel(name[1:])
    if re.match(r'^p[A-Z]', name):
        # camelCase C# param: strip 'p', lowercase the new first char
        rest = name[1:]
        return rest[0].lower() + rest[1:] if rest else rest
    return _snake_to_camel(name)


def _dto_class_from_biz(biz_class: str) -> str:
    """ClsProjectInformation → ProjectInformation"""
    return re.sub(r'^Cls', '', biz_class)


def _service_class_from_biz(biz_class: str) -> str:
    """ClsProjectInformation → ProjectInformationService"""
    return _dto_class_from_biz(biz_class) + 'Service'


def _controller_class_from_biz(biz_class: str) -> str:
    """ClsProjectInformation → ProjectInformationController"""
    return _dto_class_from_biz(biz_class) + 'Controller'


def _base_path_from_biz(biz_class: str) -> str:
    """/api/project-informations"""
    dto_name = _dto_class_from_biz(biz_class)
    return '/api/' + _pascal_to_kebab(dto_name) + 's'


# ─── Java type inference ──────────────────────────────────────────────────────

_DECIMAL_SUFFIXES = ('_AMT', '_AMOUNT', '_PRICE', '_RATE', '_BAL', '_BALANCE')
_DATE_SUFFIXES    = ('_DT', '_DATE', '_DATETIME')
_INT_SUFFIXES     = ('_SEQ', '_NO', '_NUM')


def _infer_java_type(db_field: str) -> str:
    upper = db_field.upper()
    if any(upper.endswith(s) for s in _DECIMAL_SUFFIXES):
        return 'BigDecimal'
    if any(upper.endswith(s) for s in _DATE_SUFFIXES):
        return 'String'   # keep as String; engineer can refine to LocalDate
    if any(upper.endswith(s) for s in _INT_SUFFIXES):
        return 'Integer'
    return 'String'


# ─── Session / header detection ───────────────────────────────────────────────

_SESSION_DTO_FIELDS = frozenset({'USER_ID', 'BRANCH_ID', 'COMP_ID', 'ORG_ID'})

_HEADER_MAP = {
    'USER_ID':   'X-User-Id',
    'BRANCH_ID': 'X-Branch-Id',
    'COMP_ID':   'X-Comp-Id',
    'ORG_ID':    'X-Org-Id',
}

_SESSION_JAVA_NAMES = {
    'userid':   'X-User-Id',
    'branchid': 'X-Branch-Id',
    'compid':   'X-Comp-Id',
    'orgid':    'X-Org-Id',
}


def _is_session_param(java_name: str) -> bool:
    """branchId, userId → True (case-insensitive suffix match)"""
    lower = java_name.lower()
    return any(lower.endswith(k) for k in _SESSION_JAVA_NAMES)


def _header_name_for(java_name: str) -> str:
    """branchId → X-Branch-Id"""
    lower = java_name.lower()
    for key, header in _SESSION_JAVA_NAMES.items():
        if lower.endswith(key):
            return header
    return f'X-{java_name}'


# ─── HTTP method / path inference ─────────────────────────────────────────────

def _infer_http_verb(method_name: str) -> str:
    name = method_name.lower()
    if any(x in name for x in ('save', 'insert', 'create', 'add')):
        return 'PostMapping'
    if any(x in name for x in ('update', 'edit', 'modify', 'change')):
        return 'PutMapping'
    if any(x in name for x in ('delete', 'remove')):
        return 'DeleteMapping'
    return 'GetMapping'


def _infer_path_suffix(method_name: str, simple_params: list[dict]) -> str:
    """
    GetProjectById  → "/{projectId}"
    GetAllProjects  → ""
    GetStatusList   → "/status-list"
    SaveX / UpdateX → ""  (caller already uses PostMapping / PutMapping)
    """
    name = method_name.lower()

    # ById / ByCode / ByKey → path variable from first non-session param
    if re.search(r'by(id|code|key|name)$', name):
        for p in simple_params:
            if not _is_session_param(p['java_name']):
                return f'"/{{{p["java_name"]}}}"'
        return '"/{id}"'

    # GetAll* → base path, no suffix
    if name.startswith('getall') or name.startswith('selectall'):
        return '""'

    # Get{Resource} / Get{Resource}List — strip 'Get', convert to kebab
    for pfx in ('get', 'select', 'find', 'fetch', 'list'):
        if name.startswith(pfx):
            resource = method_name[len(pfx):]        # preserve original case
            kebab    = _pascal_to_kebab(resource).strip('-')
            if kebab:
                return f'"/{kebab}"'
            break

    return '""'


# ─── DTO field collection ─────────────────────────────────────────────────────

def _collect_dto_fields(service_methods: list) -> list[dict]:
    """
    Scans all BIZ methods and collects unique DTO fields:
      - sp_parameter dto_field (non-empty, non-session)
      - output_reads with assignment to obj.FIELD pattern
    Returns list of {db_field, java_field, java_type, getter, setter}.
    """
    seen: dict[str, dict] = {}

    for m in service_methods:
        for p in m.get('sp_parameters', []):
            field = p.get('dto_field', '').strip()
            if field and field not in _SESSION_DTO_FIELDS and field not in seen:
                jf = _snake_to_camel(field)
                seen[field] = {
                    'db_field':  field,
                    'java_field': jf,
                    'java_type':  _infer_java_type(field),
                    'getter':    'get' + _snake_to_pascal(field),
                    'setter':    'set' + _snake_to_pascal(field),
                }

        for o in m.get('output_reads', []):
            target = o.get('assignment_target', '')
            om     = re.match(r'\w+\.(\w+)$', target)
            if om:
                field = om.group(1)
                if field not in _SESSION_DTO_FIELDS and field not in seen:
                    jf = _snake_to_camel(field)
                    seen[field] = {
                        'db_field':  field,
                        'java_field': jf,
                        'java_type':  _infer_java_type(field),
                        'getter':    'get' + _snake_to_pascal(field),
                        'setter':    'set' + _snake_to_pascal(field),
                    }

    return list(seen.values())


# ─── Method parameter analysis ────────────────────────────────────────────────

def _analyse_method_params(method: dict) -> dict:
    """
    Returns {
      needs_dto_body:  bool,
      simple_params:   [{java_name, header, kind='path'|'header'|'param'}],
      session_headers: [{java_name, header}],
      output_params:   [{param_name, java_name, dto_field}],
      has_error_check: bool,
    }
    """
    sp_params       = method.get('sp_parameters', [])
    output_reads    = method.get('output_reads', [])
    method_params   = method.get('parameters', [])
    execute_type    = method.get('execute_type', '')

    # DTO body: any input sp param with a dto_field (non-session)
    dto_fields = [p for p in sp_params
                  if p.get('dto_field') and p['dto_field'] not in _SESSION_DTO_FIELDS
                  and p.get('direction', 'Input') == 'Input']
    needs_dto_body = bool(dto_fields)

    # Session headers from dto_field == USER_ID / BRANCH_ID
    session_headers = []
    seen_headers: set = set()
    for p in sp_params:
        field = p.get('dto_field', '')
        if field in _SESSION_DTO_FIELDS and field in _HEADER_MAP:
            java_name = _snake_to_camel(field)
            if java_name not in seen_headers:
                session_headers.append({'java_name': java_name, 'header': _HEADER_MAP[field]})
                seen_headers.add(java_name)

    # Simple method-level params (from C# method signature, not DTO)
    # Skip params that ARE the DTO object (name starts with 'obj' by convention)
    simple_params = []
    for p in method_params:
        cs_name = p.get('name', '')
        if cs_name.startswith('obj'):
            continue  # This is the DTO object param; body is already handled
        java_name = _sp_param_to_java(cs_name)
        if _is_session_param(java_name):
            header = _header_name_for(java_name)
            if java_name not in seen_headers:
                session_headers.append({'java_name': java_name, 'header': header})
                seen_headers.add(java_name)
        else:
            simple_params.append({'java_name': java_name, 'cs_name': cs_name, 'kind': 'param'})

    # Mark ById params as path variables
    verb = _infer_http_verb(method.get('method_name', ''))
    if verb in ('GetMapping', 'DeleteMapping'):
        path_suffix = _infer_path_suffix(method['method_name'], simple_params)
        if '{' in path_suffix:
            for p in simple_params:
                if f'{{{p["java_name"]}}}' in path_suffix:
                    p['kind'] = 'path'

    # Output params (excluding perror_msg)
    output_params = []
    for o in output_reads:
        pname  = o.get('param_name', '')
        target = o.get('assignment_target', '')
        if 'error' in pname.lower() or 'err' in pname.lower():
            continue
        om = re.match(r'\w+\.(\w+)$', target)
        dto_fld = om.group(1) if om else ''
        if dto_fld and dto_fld not in _SESSION_DTO_FIELDS:
            output_params.append({
                'param_name': pname,
                'java_name':  _sp_param_to_java(pname),
                'dto_field':  dto_fld,
                'java_setter': 'set' + _snake_to_pascal(dto_fld),
            })

    # Error check
    has_error_check = any(
        'error' in o.get('param_name', '').lower() or 'err' in o.get('param_name', '').lower()
        for o in output_reads
    )

    return {
        'needs_dto_body':  needs_dto_body,
        'simple_params':   simple_params,
        'session_headers': session_headers,
        'output_params':   output_params,
        'has_error_check': has_error_check,
    }


# ─── DTO renderer ─────────────────────────────────────────────────────────────

def _render_dto(dto_class: str, fields: list[dict], package: str) -> str:
    L: list[str] = []
    L.append(f'package {package};')
    L.append('')
    L.append('import lombok.Data;')
    need_bd = any(f['java_type'] == 'BigDecimal' for f in fields)
    if need_bd:
        L.append('import java.math.BigDecimal;')
    L.append('')
    L.append('@Data')
    L.append(f'public class {dto_class} {{')
    for f in fields:
        L.append(f"    private {f['java_type']} {f['java_field']};")
    L.append('}')
    return '\n'.join(L)


# ─── Controller renderer ──────────────────────────────────────────────────────

def _render_controller(
    ctrl_class:  str,
    svc_class:   str,
    dto_class:   str,
    biz_methods: list[dict],
    package:     str,
    base_path:   str,
) -> str:
    L: list[str] = []
    L.append(f'package {package};')
    L.append('')
    L.append('import lombok.RequiredArgsConstructor;')
    L.append('import org.springframework.http.ResponseEntity;')
    L.append('import org.springframework.web.bind.annotation.*;')
    L.append('import java.util.List;')
    L.append('import java.util.Map;')
    L.append('')
    L.append(f'@RestController')
    L.append(f'@RequestMapping("{base_path}")')
    L.append('@RequiredArgsConstructor')
    L.append(f'public class {ctrl_class} {{')
    L.append('')
    L.append(f'    private final {svc_class} service;')
    L.append('')

    for m in biz_methods:
        method_name = m['method_name']
        java_method = method_name[0].lower() + method_name[1:]
        execute     = m.get('execute_type', '')
        verb        = _infer_http_verb(method_name)
        analysis    = _analyse_method_params(m)

        needs_dto   = analysis['needs_dto_body']
        simple_p    = analysis['simple_params']
        session_h   = analysis['session_headers']
        out_params  = analysis['output_params']

        # Return type
        if execute in ('Reader', 'DataTable', 'DataSet'):
            return_type = 'List<Map<String, Object>>'
        elif needs_dto or out_params:
            return_type = dto_class
        else:
            return_type = 'void'

        # Path annotation
        path_suffix = _infer_path_suffix(method_name, simple_p)
        if path_suffix and path_suffix != '""':
            L.append(f'    @{verb}({path_suffix})')
        else:
            L.append(f'    @{verb}')

        # Method signature
        params_sig: list[str] = []
        if needs_dto:
            params_sig.append(f'@RequestBody {dto_class} dto')
        for p in simple_p:
            if p['kind'] == 'path':
                params_sig.append(f'@PathVariable String {p["java_name"]}')
            else:
                params_sig.append(f'@RequestParam(required = false) String {p["java_name"]}')
        for h in session_h:
            params_sig.append(f'@RequestHeader("{h["header"]}") String {h["java_name"]}')

        sig_str = ', '.join(params_sig)
        if return_type == 'void':
            L.append(f'    public ResponseEntity<Void> {java_method}({sig_str}) {{')
        else:
            L.append(f'    public ResponseEntity<{return_type}> {java_method}({sig_str}) {{')

        # Call service
        call_args: list[str] = []
        if needs_dto:
            call_args.append('dto')
        for p in simple_p:
            call_args.append(p['java_name'])
        for h in session_h:
            call_args.append(h['java_name'])

        call_str = ', '.join(call_args)
        if return_type == 'void':
            L.append(f'        service.{java_method}({call_str});')
            L.append('        return ResponseEntity.ok().build();')
        else:
            L.append(f'        return ResponseEntity.ok(service.{java_method}({call_str}));')

        L.append('    }')
        L.append('')

    L.append('}')
    return '\n'.join(L)


# ─── Service renderer ─────────────────────────────────────────────────────────

def _render_service(
    svc_class:   str,
    dto_class:   str,
    biz_methods: list[dict],
    package:     str,
) -> str:
    L: list[str] = []
    L.append(f'package {package};')
    L.append('')
    L.append('import lombok.RequiredArgsConstructor;')
    L.append('import org.springframework.jdbc.core.JdbcTemplate;')
    L.append('import org.springframework.jdbc.core.ColumnMapRowMapper;')
    L.append('import org.springframework.jdbc.core.namedparam.MapSqlParameterSource;')
    L.append('import org.springframework.jdbc.core.simple.SimpleJdbcCall;')
    L.append('import org.springframework.stereotype.Service;')
    L.append('import org.springframework.transaction.annotation.Transactional;')
    L.append('import org.springframework.util.StringUtils;')
    L.append('import java.util.List;')
    L.append('import java.util.Map;')
    L.append('')
    L.append('@Service')
    L.append('@RequiredArgsConstructor')
    L.append(f'public class {svc_class} {{')
    L.append('')
    L.append('    private final JdbcTemplate jdbcTemplate;')
    L.append('')

    for m in biz_methods:
        method_name = m['method_name']
        java_method = method_name[0].lower() + method_name[1:]
        sp_name     = m.get('stored_procedure', '')
        execute     = m.get('execute_type', '')
        sp_params   = m.get('sp_parameters', [])
        analysis    = _analyse_method_params(m)

        needs_dto   = analysis['needs_dto_body']
        simple_p    = analysis['simple_params']
        session_h   = analysis['session_headers']
        out_params  = analysis['output_params']
        error_check = analysis['has_error_check']

        # Return type
        if execute in ('Reader', 'DataTable', 'DataSet'):
            return_type = 'List<Map<String, Object>>'
        elif needs_dto or out_params:
            return_type = dto_class
        else:
            return_type = 'void'

        # Method signature
        params_sig: list[str] = []
        if needs_dto:
            params_sig.append(f'{dto_class} dto')
        for p in simple_p:
            params_sig.append(f'String {p["java_name"]}')
        for h in session_h:
            params_sig.append(f'String {h["java_name"]}')

        sig_str = ', '.join(params_sig)

        if execute == 'NonQuery':
            L.append('    @Transactional')
        L.append(f'    public {return_type} {java_method}({sig_str}) {{')

        # SimpleJdbcCall setup
        if execute in ('Reader', 'DataTable', 'DataSet'):
            L.append(f'        SimpleJdbcCall jdbcCall = new SimpleJdbcCall(jdbcTemplate)')
            L.append(f'            .withProcedureName("{sp_name}")')
            L.append(f'            .returningResultSet("data", new ColumnMapRowMapper());')
        else:
            L.append(f'        SimpleJdbcCall jdbcCall = new SimpleJdbcCall(jdbcTemplate)')
            L.append(f'            .withProcedureName("{sp_name}");')

        # Build MapSqlParameterSource
        input_params = [p for p in sp_params
                        if p.get('direction', 'Input') == 'Input']

        if input_params:
            L.append('')
            L.append('        MapSqlParameterSource params = new MapSqlParameterSource()')
            for idx, p in enumerate(input_params):
                p_name = p['param_name']
                field  = p.get('dto_field', '')
                java_p = _sp_param_to_java(p_name)
                suffix = ';' if idx == len(input_params) - 1 else ''

                if field and field not in _SESSION_DTO_FIELDS:
                    # From DTO
                    getter = 'get' + _snake_to_pascal(field)
                    L.append(f'            .addValue("{p_name}", dto.{getter}()){suffix}')
                elif field in _SESSION_DTO_FIELDS:
                    # From session header
                    header_var = _snake_to_camel(field)
                    L.append(f'            .addValue("{p_name}", {header_var}){suffix}')
                else:
                    # Direct local variable
                    L.append(f'            .addValue("{p_name}", {java_p}){suffix}')
        else:
            L.append('')
            L.append('        MapSqlParameterSource params = new MapSqlParameterSource();')

        # Execute
        L.append('')
        L.append('        Map<String, Object> out = jdbcCall.execute(params);')

        # Error check
        if error_check:
            error_param = next(
                (p['param_name'] for p in m.get('output_reads', [])
                 if 'error' in p.get('param_name', '').lower() or 'err' in p.get('param_name', '').lower()),
                'perror_msg',
            )
            L.append('')
            L.append(f'        String errMsg = (String) out.get("{error_param}");')
            L.append('        if (StringUtils.hasText(errMsg)) {')
            L.append('            throw new RuntimeException(errMsg);')
            L.append('        }')

        # Map output params back to DTO
        if out_params:
            L.append('')
            for o in out_params:
                L.append(f'        dto.{o["java_setter"]}((String) out.get("{o["param_name"]}"));')

        # Return
        if return_type == 'void':
            pass
        elif execute in ('Reader', 'DataTable', 'DataSet'):
            L.append('')
            L.append('        @SuppressWarnings("unchecked")')
            L.append('        List<Map<String, Object>> result = (List<Map<String, Object>>) out.get("data");')
            L.append('        return result;')
        else:
            L.append('        return dto;')

        L.append('    }')
        L.append('')

    L.append('}')
    return '\n'.join(L)


# ─── Public API ───────────────────────────────────────────────────────────────

def generate(biz_data: dict, package: str = 'com.example') -> dict:
    """
    Generate Spring Boot scaffolding from biz_parser JSON.

    Returns:
        {
          dto_class, controller_class, service_class,
          dto_file, controller_file, service_file,
          summary
        }
    """
    cls_name     = biz_data['class_info']['class_name']
    methods      = biz_data['service_methods']

    dto_class    = _dto_class_from_biz(cls_name)
    svc_class    = _service_class_from_biz(cls_name)
    ctrl_class   = _controller_class_from_biz(cls_name)
    base_path    = _base_path_from_biz(cls_name)

    dto_fields   = _collect_dto_fields(methods)

    dto_src   = _render_dto(dto_class, dto_fields, package)
    ctrl_src  = _render_controller(ctrl_class, svc_class, dto_class, methods, package, base_path)
    svc_src   = _render_service(svc_class, dto_class, methods, package)

    # Build structured endpoint list for report consumption
    _verb_map = {
        'PostMapping': 'POST', 'PutMapping': 'PUT',
        'DeleteMapping': 'DELETE', 'GetMapping': 'GET',
    }
    endpoints = []
    for m in methods:
        m_name   = m['method_name']
        analysis = _analyse_method_params(m)
        verb_ann = _infer_http_verb(m_name)
        suffix   = _infer_path_suffix(m_name, analysis['simple_params'])
        # Strip surrounding quotes from suffix
        suffix_clean = suffix.strip('"')
        endpoints.append({
            'method_name': m_name,
            'http_verb':   _verb_map.get(verb_ann, 'GET'),
            'path':        base_path + suffix_clean,
            'sp_name':     m.get('stored_procedure', ''),
        })

    return {
        'dto_class':        dto_class,
        'controller_class': ctrl_class,
        'service_class':    svc_class,
        'base_path':        base_path,
        'dto_file':         dto_src,
        'controller_file':  ctrl_src,
        'service_file':     svc_src,
        'endpoints':        endpoints,
        'summary': {
            'dto_fields':   len(dto_fields),
            'endpoints':    len(methods),
            'package':      package,
        },
    }


# ─── CLI ──────────────────────────────────────────────────────────────────────

def main() -> None:
    if len(sys.argv) < 2:
        print('Usage: springboot_generator.py <biz.json> [output_dir] [package]')
        sys.exit(1)

    biz_data   = json.loads(Path(sys.argv[1]).read_text(encoding='utf-8'))
    output_dir = Path(sys.argv[2]) if len(sys.argv) > 2 else Path('.')
    package    = sys.argv[3] if len(sys.argv) > 3 else 'com.example'

    result = generate(biz_data, package)
    output_dir.mkdir(parents=True, exist_ok=True)

    dto_path  = output_dir / f"{result['dto_class']}.java"
    ctrl_path = output_dir / f"{result['controller_class']}.java"
    svc_path  = output_dir / f"{result['service_class']}.java"

    dto_path.write_text(result['dto_file'],        encoding='utf-8')
    ctrl_path.write_text(result['controller_file'], encoding='utf-8')
    svc_path.write_text(result['service_file'],     encoding='utf-8')

    s = result['summary']
    print(f"Generated : {result['dto_class']} (Spring Boot)")
    print(f"  Package       : {s['package']}")
    print(f"  Base path     : {result['base_path']}")
    print(f"  DTO fields    : {s['dto_fields']}")
    print(f"  Endpoints     : {s['endpoints']}")
    print(f"  DTO    -> {dto_path}")
    print(f"  Ctrl   -> {ctrl_path}")
    print(f"  Service-> {svc_path}")


if __name__ == '__main__':
    main()
