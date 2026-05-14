#!/usr/bin/env python3
"""
Module 7: LLM Client (Claude)
Targeted translation of complex C# logic using Anthropic API with prompt caching.

Three entry points:
  translate_event_handler()  — C# event handler → Angular TypeScript method
  translate_biz_method()     — BIZ layer method → Angular service method stub
  review_angular_component() — Review generated component for issues
"""

from __future__ import annotations

import json
import os
import re
import sys
from pathlib import Path

try:
    import anthropic
    _HAS_SDK = True
except ImportError:
    _HAS_SDK = False

MODEL      = "claude-sonnet-4-6"
MAX_TOKENS = 4096

# ─── Static system prompt (cached on first call) ───────────────────────────────
# Combined with the registry YAML this easily exceeds the 2048-token minimum
# required for Sonnet 4.6 prompt caching.

_SYSTEM_STATIC = """\
You are an expert software migration assistant specialising in converting legacy
.NET WebForms applications (using the Leadsoft.UI custom control library) to
modern Angular 20 + Spring Boot architectures.

=============================================================================
SOURCE STACK
=============================================================================
Frontend : ASP.NET WebForms + Leadsoft.UI control library
Backend  : C# BIZ-layer classes that call stored procedures via DSSQLParam
Session  : Session["USER_ID"], Session["BRANCH_ID"], Session["COMPANY_ID"]

=============================================================================
TARGET STACK
=============================================================================
Frontend : Angular 20, standalone components, Signals API, FormBuilder,
           microfont-poc component library
Backend  : Spring Boot — @RestController, @Service, SimpleJdbcCall,
           @Data Lombok DTOs
Auth     : HTTP request headers (X-User-Id, X-Branch-Id, X-Company-Id)

=============================================================================
LEADSOFT.UI → MICROFONT-POC CONTROL MAP
=============================================================================
LsTextBox / Leadsoft_TextBoxClass
  → <app-input-text-box [frmGroup]="form" [controlName]="'field'" [label]="'Label'">

LsDropDownList / Leadsoft_DropDownListClass
  → <app-select [frmGroup]="form" [controlName]="'field'" [label]="'Label'"
                [dataSource]="source$()">

LsGridView / Leadsoft_GridViewClass
  → <app-grid [data]="gridData$()" [columns]="columns">

LsNavBar save/delete/clear/refresh buttons
  → <app-save>, <app-delete>, <app-clear>, <app-refresh>  (click) handlers

LsLabel / Leadsoft_LabelClass
  → <app-input-text-box [isReadonly]="true">

LsTextArea / Leadsoft_TextAreaClass
  → <app-textarea [frmGroup]="form" [controlName]="'field'" [label]="'Label'">

LsDatePicker / Leadsoft_DatePickerClass
  → <app-date-picker [frmGroup]="form" [controlName]="'field'" [label]="'Label'">

LsCheckBox / Leadsoft_CheckBoxClass
  → <app-checkbox [frmGroup]="form" [controlName]="'field'" [label]="'Label'">

=============================================================================
ANGULAR 20 PATTERNS
=============================================================================
- Dependency injection : inject(ServiceClass)  (NOT constructor injection)
- Reactive state       : signal<T>(initialValue)
- Derived state        : computed(() => ...)
- Forms                : FormBuilder.group({ field: ['', [Validators.required]] })
- HTTP                 : inject(HttpClient).post<T>(url, body)
- Component decorator  : @Component({ standalone: true, imports: [...] })
- Lifecycle            : ngOnInit(): void { ... }

=============================================================================
C# → TYPESCRIPT TRANSLATION RULES
=============================================================================
Session["KEY"]                  → injected header value or signal from auth service
DataTable / DataSet             → any[]  (typed as interface[] when fields are known)
BIZ.Method(obj)                 → this.service.methodName(dto).subscribe(res => ...)
StringUtils.IsNullOrWhiteSpace  → !value?.trim()
Control.LS_DataValue            → this.form.get('controlName')?.value
Control.Text                    → this.form.get('controlName')?.value
if (dt.Rows.Count > 0)          → if (data?.length)
dt.Rows[0]["FIELD"]             → data[0]?.['FIELD']
MessageBox.Show(msg)            → this.toast.show(msg)  (or console.warn for stubs)
Response.Redirect(url)          → this.router.navigate([url])

=============================================================================
OUTPUT RULES
=============================================================================
- Return ONLY compilable code. No markdown prose outside code blocks.
- For TypeScript: return just the method body or class fragment requested.
- For reviews   : return a JSON object with keys issues[], suggestions[], confidence.
- Do not import React, Vue, or any non-Angular library.
- Prefer explicit TypeScript types over `any` wherever possible.
"""


# ─── Helpers ──────────────────────────────────────────────────────────────────

def _load_registry_text(registry_path: str) -> str:
    path = Path(registry_path)
    if path.exists():
        return path.read_text(encoding='utf-8')
    return "# Registry file not found — proceeding without it"


def _get_client() -> "anthropic.Anthropic":
    if not _HAS_SDK:
        raise ImportError(
            "anthropic package not installed. Run: pip install anthropic"
        )
    api_key = os.getenv("ANTHROPIC_API_KEY")
    if not api_key:
        raise ValueError(
            "ANTHROPIC_API_KEY environment variable not set. Please set it in .env or export it."
        )
    return anthropic.Anthropic(api_key=api_key)


def _system_blocks(registry_path: str) -> list:
    """Build system message array with two cache breakpoints."""
    registry_text = _load_registry_text(registry_path)
    return [
        {
            "type": "text",
            "text": _SYSTEM_STATIC,
            "cache_control": {"type": "ephemeral"},
        },
        {
            "type": "text",
            "text": f"# Mapping Registry (source of truth for control selectors)\n\n```yaml\n{registry_text}\n```",
            "cache_control": {"type": "ephemeral"},
        },
    ]


def _call(system_blocks: list, user_prompt: str) -> tuple[str, dict]:
    """Make one API call; return (text_response, usage_dict)."""
    client = _get_client()
    response = client.messages.create(
        model=MODEL,
        max_tokens=MAX_TOKENS,
        system=system_blocks,
        messages=[{"role": "user", "content": user_prompt}],
    )
    text = next((b.text for b in response.content if b.type == "text"), "")
    usage = {
        "input_tokens":                getattr(response.usage, "input_tokens", 0),
        "output_tokens":               getattr(response.usage, "output_tokens", 0),
        "cache_creation_input_tokens": getattr(response.usage, "cache_creation_input_tokens", 0),
        "cache_read_input_tokens":     getattr(response.usage, "cache_read_input_tokens", 0),
    }
    return text, usage


# ─── Public API ───────────────────────────────────────────────────────────────

def translate_event_handler(
    handler: dict,
    codebehind_data: dict,
    registry_path: str,
) -> dict:
    """
    Translate a single C# event handler to an Angular TypeScript method.

    Args:
        handler         : One entry from codebehind_data['event_handlers']
        codebehind_data : Full codebehind parser output (for page-level context)
        registry_path   : Path to mapping_registry.yaml

    Returns:
        { ts_method: str, usage: dict, error: str|None }
    """
    handler_name  = handler.get("name", "unknown")
    biz_calls     = handler.get("biz_calls", [])
    session_reads = handler.get("session_reads", [])
    ctrl_reads    = handler.get("control_reads", [])
    ctrl_writes   = handler.get("control_writes", [])

    biz_lines = "\n".join(
        f"  - {b.get('class', b.get('class_name', ''))}"
        f".{b.get('method', b.get('method_name', ''))}"
        f"({b.get('args_raw', '')})"
        for b in biz_calls
    ) or "  (none)"

    session_lines = "\n".join(
        f"  - Session[\"{s.get('key', '')}\"]" for s in session_reads
    ) or "  (none)"

    read_lines = "\n".join(
        f"  - {r.get('control_id', '')}.{r.get('property', '')}"
        for r in ctrl_reads
    ) or "  (none)"

    write_lines = "\n".join(
        f"  - {w.get('control_id', '')}.{w.get('property', '')} = {w.get('value_expr', '')}"
        for w in ctrl_writes
    ) or "  (none)"

    page_class = codebehind_data.get("class_info", {}).get("class_name", "UnknownPage")

    # Build camelCase Angular method name from C# handler name
    raw      = handler_name.replace("_", "")
    ts_name  = raw[0].lower() + raw[1:] if raw else "onEvent"

    prompt = f"""\
Translate the C# event handler `{handler_name}` (from class `{page_class}`) \
to an Angular 20 TypeScript method.

## Handler analysis
BIZ calls (map to Angular service calls):
{biz_lines}

Session reads (replace with injected values or signals):
{session_lines}

Control reads (replace with form.get('field')?.value or signal values):
{read_lines}

Control writes (replace with signal assignments or form.patchValue()):
{write_lines}

## Requirements
1. Name the method `{ts_name}()` (camelCase, no parameters unless essential).
2. Use `this.service.methodName(dto).subscribe({{ next, error }})` for BIZ calls.
3. Replace Session reads with constructor-injected values or component signals.
4. Replace control writes with Angular form/signal updates.
5. Include TypeScript types; no `any` unless truly unavoidable.
6. Return ONLY the method body — no surrounding class or imports.
"""
    try:
        text, usage = _call(_system_blocks(registry_path), prompt)
        return {"ts_method": text, "usage": usage, "error": None}
    except Exception as exc:
        return {"ts_method": "", "usage": {}, "error": str(exc)}


def translate_biz_method(
    method: dict,
    biz_data: dict,
    registry_path: str,
) -> dict:
    """
    Translate a BIZ-layer service method to an Angular service method stub.

    Args:
        method        : One entry from biz_data['service_methods']
        biz_data      : Full biz parser output
        registry_path : Path to mapping_registry.yaml

    Returns:
        { ts_service_method: str, usage: dict, error: str|None }
    """
    method_name  = method.get("method_name", "unknown")
    sp_name      = method.get("sp_name", "")
    sp_params    = method.get("sp_parameters", [])
    output_reads = method.get("output_reads", [])
    http_verb    = method.get("http_verb", "GET").lower()

    param_lines = "\n".join(
        f"  - {p.get('sp_param', '')} → DTO.{p.get('dto_field', '')} ({p.get('direction', 'IN')})"
        for p in sp_params
    ) or "  (none)"

    output_lines = "\n".join(
        f"  - {o.get('assignment_target', '')} = OUT:{o.get('out_param', '')}"
        for o in output_reads
    ) or "  (none)"

    biz_class = biz_data.get("class_info", {}).get("class_name", "UnknownBiz")

    prompt = f"""\
Translate the BIZ method `{biz_class}.{method_name}` to an Angular service method.

## Stored Procedure: `{sp_name}`
Input parameters:
{param_lines}

Output reads:
{output_lines}

HTTP verb inferred: `{http_verb.upper()}`

## Requirements
1. Return a TypeScript method for an Angular @Injectable service class.
2. Use `this.http.{http_verb}<ReturnType>(this.apiUrl + path, body?)`.
3. Use correct HTTP verb: POST (save/insert), PUT (update), DELETE (delete), GET (query).
4. Return type: `Observable<any>` unless output reads make a tighter type obvious.
5. The method signature should accept a DTO parameter for POST/PUT; id parameters for GET/DELETE.
6. Return ONLY the method body — no class wrapper or imports.
"""
    try:
        text, usage = _call(_system_blocks(registry_path), prompt)
        return {"ts_service_method": text, "usage": usage, "error": None}
    except Exception as exc:
        return {"ts_service_method": "", "usage": {}, "error": str(exc)}


def review_angular_component(
    ts_content: str,
    html_content: str,
    aspx_data: dict,
    registry_path: str,
) -> dict:
    """
    Review a generated Angular component for correctness and completeness.

    Args:
        ts_content    : Content of the generated .ts file
        html_content  : Content of the generated .html file
        aspx_data     : Original ASPX parser output (used to count source controls)
        registry_path : Path to mapping_registry.yaml

    Returns:
        { issues: list, suggestions: list, confidence: int, usage: dict, error: str|None }
    """
    page_meta      = aspx_data.get("page_directive", aspx_data.get("page_metadata", {}))
    total_controls = len(aspx_data.get("leadsoft_controls", []))
    page_title     = page_meta.get("Title", page_meta.get("title", "N/A"))

    prompt = f"""\
Review this generated Angular 20 component for correctness and completeness.

## Source page info
- Title           : {page_title}
- Leadsoft controls in original ASPX : {total_controls}

## Generated TypeScript
```typescript
{ts_content}
```

## Generated HTML
```html
{html_content}
```

## Review checklist
1. Are all {total_controls} Leadsoft controls from the ASPX represented?
2. Are FormBuilder types correct (string, number, boolean)?
3. Are signal<T>() declarations properly typed?
4. Are microfont-poc selectors correct (app-input-text-box, app-select, app-grid …)?
5. Are (click) / (valueChange) event bindings wired to real methods?
6. Are there <!-- TODO --> comments indicating unmapped controls?
7. Are Angular standalone imports complete?
8. Is the component selector valid kebab-case?

## Output format
Respond with ONLY a raw JSON object (no markdown fences, no prose):
{{"issues": ["…"], "suggestions": ["…"], "confidence": 85}}

Where confidence is 0–100 (100 = production-ready, 0 = needs full manual rewrite).
"""
    try:
        text, usage = _call(_system_blocks(registry_path), prompt)
        text = text.strip()
        # Strip any markdown fences the model may have added
        text = re.sub(r'^```[a-z]*\n?', '', text)
        text = re.sub(r'\n?```$', '', text)
        try:
            result = json.loads(text)
        except json.JSONDecodeError:
            m = re.search(r'\{[\s\S]*\}', text)
            result = json.loads(m.group()) if m else {
                "issues": ["Could not parse LLM response"],
                "suggestions": [],
                "confidence": 50,
            }
        result.setdefault("issues", [])
        result.setdefault("suggestions", [])
        result.setdefault("confidence", 50)
        result["usage"] = usage
        result["error"] = None
        return result
    except Exception as exc:
        return {"issues": [], "suggestions": [], "confidence": 0, "usage": {}, "error": str(exc)}


# ─── CLI (quick manual test) ──────────────────────────────────────────────────

if __name__ == "__main__":
    if len(sys.argv) < 6 or sys.argv[1] != "review":
        print("Usage: python claude_client.py review <ts_file> <html_file> <aspx.json> <registry.yaml>")
        sys.exit(1)

    ts_content   = Path(sys.argv[2]).read_text(encoding='utf-8')
    html_content = Path(sys.argv[3]).read_text(encoding='utf-8')
    aspx_data    = json.loads(Path(sys.argv[4]).read_text(encoding='utf-8'))
    registry     = sys.argv[5]

    result = review_angular_component(ts_content, html_content, aspx_data, registry)
    print(json.dumps(result, indent=2))
