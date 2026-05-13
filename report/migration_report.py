#!/usr/bin/env python3
"""
Module 8: Migration Report
Produces a per-page Markdown migration report from the outputs of all
previous converter modules.
"""

from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path


# ─── Confidence scoring ───────────────────────────────────────────────────────

def _confidence_score(
    angular_result: dict,
    springboot_result: dict | None,
    llm_review: dict | None,
) -> int:
    """
    0-100 score based on:
      - Fraction of controls mapped automatically   (up to -40)
      - Number of manual review items               (up to -30)
      - LLM-reported issues, blended with LLM score (up to -20)
    """
    score = 100

    summary = angular_result.get("summary", {})
    total   = (
        summary.get("form_fields", 0)
        + summary.get("grids", 0)
        + summary.get("signals", 0)
        + summary.get("manual_review", 0)
    )
    manual = summary.get("manual_review", 0)
    if total > 0:
        score -= int((manual / total) * 40)

    manual_items = angular_result.get("manual_review_items", [])
    score -= min(len(manual_items) * 5, 30)

    if llm_review and not llm_review.get("error"):
        issues   = llm_review.get("issues", [])
        llm_conf = llm_review.get("confidence", 100)
        score   -= min(len(issues) * 5, 20)
        score    = int((score + llm_conf) / 2)

    return max(0, min(100, score))


# ─── Public API ───────────────────────────────────────────────────────────────

def generate_report(
    aspx_data: dict,
    codebehind_data: dict,
    biz_data: dict | None,
    angular_result: dict,
    springboot_result: dict | None,
    llm_review: dict | None = None,
    output_dir: str = ".",
) -> str:
    """
    Generate a Markdown migration report for a single converted page.

    Args:
        aspx_data        : Output of parse_aspx()
        codebehind_data  : Output of parse_codebehind()
        biz_data         : Output of parse_biz()  (may be None)
        angular_result   : Output of generate_angular()
        springboot_result: Output of generate_springboot()  (may be None)
        llm_review       : Output of review_angular_component()  (may be None)
        output_dir       : Directory to write the report file

    Returns:
        Absolute path to the generated .md file
    """
    class_info = codebehind_data.get("class_info", {})
    page_meta  = aspx_data.get("page_directive", aspx_data.get("page_metadata", {}))

    class_name  = class_info.get("class_name", "UnknownPage")
    page_title  = page_meta.get("Title", page_meta.get("title", class_name))
    namespace   = class_info.get("namespace", "")

    summary      = angular_result.get("summary", {})
    manual_items = angular_result.get("manual_review_items", [])

    conf_score = _confidence_score(angular_result, springboot_result, llm_review)
    if conf_score >= 80:
        conf_label = "HIGH"
        conf_badge = ":white_check_mark:"
    elif conf_score >= 50:
        conf_label = "MEDIUM"
        conf_badge = ":warning:"
    else:
        conf_label = "LOW"
        conf_badge = ":x:"

    comp_name = angular_result.get("component_name", "")
    selector  = angular_result.get("selector", "")

    lines: list[str] = []

    # ── Header ────────────────────────────────────────────────────────────────
    lines += [
        f"# Migration Report: {page_title}",
        "",
        f"> **Generated:** {datetime.now().strftime('%Y-%m-%d %H:%M')}  ",
        f"> **Source class:** `{namespace}.{class_name}`  ",
        f"> **Confidence:** **{conf_score}/100 ({conf_label})** {conf_badge}",
        "",
        "---",
        "",
    ]

    # ── Generated Files ────────────────────────────────────────────────────────
    lines += ["## Generated Files", ""]

    # Angular
    lines += ["### Angular Frontend", ""]
    if angular_result.get("ts_file"):
        lines += [
            "| File | Description |",
            "|------|-------------|",
            f"| `{comp_name}.component.ts` | Standalone Angular component class |",
            f"| `{comp_name}.component.html` | Component template |",
            "",
            f"- **Component class:** `{comp_name}Component`",
            f"- **Selector:** `<{selector}>`",
            "",
        ]
    else:
        lines += ["_Angular generation skipped or failed._", ""]

    # Spring Boot
    lines += ["### Spring Boot Backend", ""]
    if springboot_result:
        dto_name  = springboot_result.get("dto_class", "")
        svc_name  = springboot_result.get("service_class", "")
        ctrl_name = springboot_result.get("controller_class", "")
        pkg       = springboot_result.get("summary", {}).get("package", "")
        base_path = springboot_result.get("base_path", "")
        ep_count  = springboot_result.get("summary", {}).get("endpoints", 0)
        lines += [
            "| File | Description |",
            "|------|-------------|",
            f"| `{dto_name}.java` | Lombok `@Data` DTO |",
            f"| `{svc_name}.java` | `@Service` with `SimpleJdbcCall` |",
            f"| `{ctrl_name}.java` | `@RestController` |",
            "",
            f"- **Package:** `{pkg}`",
            f"- **Base path:** `{base_path}`",
            f"- **Endpoints:** {ep_count}",
            "",
        ]
    else:
        lines += ["_Spring Boot generation skipped (no BIZ file provided)._", ""]

    # ── Control Mapping ────────────────────────────────────────────────────────
    total_controls = (
        summary.get("form_fields", 0)
        + summary.get("grids", 0)
        + summary.get("signals", 0)
        + summary.get("buttons", 0)
        + summary.get("manual_review", 0)
    )
    mapped_controls = total_controls - summary.get("manual_review", 0)

    lines += [
        "---",
        "",
        "## Control Mapping",
        "",
        "| Metric | Count |",
        "|--------|-------|",
        f"| Total Leadsoft controls | {total_controls} |",
        f"| Auto-mapped | {mapped_controls} |",
        f"| Manual review required | {summary.get('manual_review', 0)} |",
        f"| Form fields | {summary.get('form_fields', 0)} |",
        f"| Grid views | {summary.get('grids', 0)} |",
        f"| Signal controls (hidden data) | {summary.get('signals', 0)} |",
        f"| Navbar buttons | {summary.get('buttons', 0)} |",
        "",
    ]

    # Control detail table
    leadsoft_controls = aspx_data.get("leadsoft_controls", [])
    if leadsoft_controls:
        manual_ids = {item.get("id", "") for item in manual_items}
        lines += [
            "### Control Detail",
            "",
            "| ID | Class | Label | Status |",
            "|----|-------|-------|--------|",
        ]
        for ctrl in leadsoft_controls:
            ctrl_id  = ctrl.get("id", "")
            ctrl_cls = ctrl.get("leadsoft_class", ctrl.get("tag", ""))
            attrs    = ctrl.get("attributes", ctrl.get("attrs", {}))
            label    = attrs.get("LS_FieldLabel", attrs.get("LS_Caption", "—"))
            status   = "Manual" if ctrl_id in manual_ids else "Mapped"
            lines.append(f"| `{ctrl_id}` | `{ctrl_cls}` | {label} | {status} |")
        lines.append("")

    # ── Event Handlers ─────────────────────────────────────────────────────────
    event_handlers = codebehind_data.get("event_handlers", [])
    page_load      = codebehind_data.get("page_load")
    all_handlers   = ([page_load] if page_load else []) + event_handlers

    if all_handlers:
        lines += [
            "---",
            "",
            "## Event Handlers",
            "",
            "| Handler | Category | BIZ Calls | Status |",
            "|---------|----------|-----------|--------|",
        ]
        for h in all_handlers:
            h_name    = h.get("name", "")
            category  = h.get("category", "")
            biz_calls = h.get("biz_calls", [])
            biz_str   = ", ".join(
                f"`{b.get('class', b.get('class_name',''))}.{b.get('method', b.get('method_name',''))}`"
                for b in biz_calls[:2]
            ) or "—"
            status = "Generated" if biz_calls else "Stub"
            lines.append(f"| `{h_name}` | {category} | {biz_str} | {status} |")
        lines.append("")

    # ── REST Endpoints ─────────────────────────────────────────────────────────
    if springboot_result:
        endpoints = springboot_result.get("endpoints", [])
        if endpoints:
            lines += [
                "---",
                "",
                "## REST Endpoints",
                "",
                "| Method | Path | Service Method | Stored Procedure |",
                "|--------|------|----------------|-----------------|",
            ]
            for ep in endpoints:
                verb       = ep.get("http_verb", "GET")
                full_path  = ep.get("path", "")
                svc_method = ep.get("method_name", "")
                sp         = ep.get("sp_name", "")
                lines.append(f"| `{verb}` | `{full_path}` | `{svc_method}` | `{sp}` |")
            lines.append("")

    # ── Manual Review Items ────────────────────────────────────────────────────
    if manual_items:
        lines += [
            "---",
            "",
            "## Manual Review Required",
            "",
        ]
        for item in manual_items:
            ctrl_id = item.get("id", "")
            reason  = item.get("reason", "unmapped control")
            tag     = item.get("tag", "")
            lines.append(f"- **`{ctrl_id}`** (`{tag}`): {reason}")
        lines.append("")

    # ── LLM Review ────────────────────────────────────────────────────────────
    if llm_review and not llm_review.get("error"):
        issues      = llm_review.get("issues", [])
        suggestions = llm_review.get("suggestions", [])
        cache_read  = llm_review.get("usage", {}).get("cache_read_input_tokens", 0)
        lines += [
            "---",
            "",
            "## AI Review Notes",
            f"_(LLM confidence: {llm_review.get('confidence', '?')}/100"
            + (f", cache_read_tokens: {cache_read}" if cache_read else "") + ")_",
            "",
        ]
        if issues:
            lines += ["### Issues", ""]
            for issue in issues:
                lines.append(f"- {issue}")
            lines.append("")
        if suggestions:
            lines += ["### Suggestions", ""]
            for sug in suggestions:
                lines.append(f"- {sug}")
            lines.append("")

    # ── Next Steps ────────────────────────────────────────────────────────────
    lines += ["---", "", "## Next Steps", ""]
    if conf_score >= 80:
        lines += [
            "1. Review generated files in your IDE.",
            "2. Run `ng build` to verify TypeScript compilation.",
            "3. Wire the Angular service `apiUrl` to your environment config.",
            "4. Test the Spring Boot endpoints with Postman.",
        ]
    elif conf_score >= 50:
        lines += [
            "1. Address the manual review items listed above.",
            "2. Apply LLM suggestions if provided.",
            "3. Run `ng build` after making changes.",
            "4. Unit-test service methods before integration.",
        ]
    else:
        lines += [
            "1. Significant manual work required — use generated files as scaffolding only.",
            "2. Complete the mapping registry for unmapped controls and re-run the converter.",
            "3. Review all `<!-- TODO -->` comments in the generated HTML.",
        ]
    lines.append("")

    # ── Write file ────────────────────────────────────────────────────────────
    out_path = Path(output_dir)
    out_path.mkdir(parents=True, exist_ok=True)
    report_file = out_path / f"{class_name}_migration_report.md"
    report_file.write_text("\n".join(lines), encoding="utf-8")
    return str(report_file)


# ─── CLI ──────────────────────────────────────────────────────────────────────

if __name__ == "__main__":
    import sys

    if len(sys.argv) < 5:
        print(
            "Usage: python migration_report.py "
            "<aspx.json> <codebehind.json> <angular_result.json> [output_dir]"
        )
        sys.exit(1)

    _aspx = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
    _cb   = json.loads(Path(sys.argv[2]).read_text(encoding="utf-8"))
    _ar   = json.loads(Path(sys.argv[3]).read_text(encoding="utf-8"))
    _out  = sys.argv[4] if len(sys.argv) > 4 else "."

    _path = generate_report(_aspx, _cb, None, _ar, None, output_dir=_out)
    print(f"Report written: {_path}")
