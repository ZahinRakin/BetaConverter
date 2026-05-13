#!/usr/bin/env python3
"""
Module 9: CLI Orchestrator
convert.py — chains all converter modules for end-to-end migration of a single
.NET WebForms page to Angular 20 + Spring Boot.

Usage (minimal):
  python convert.py --aspx ProjectInfoUI.aspx --cs ProjectInfoUI.aspx.cs \
                    --registry converter/mapping/mapping_registry.yaml

Usage (full):
  python convert.py --aspx ProjectInfoUI.aspx --cs ProjectInfoUI.aspx.cs \
                    --biz ClsProjectInformation.cs \
                    --registry converter/mapping/mapping_registry.yaml \
                    --package com.bankultimus.projectinfo \
                    --output ./generated/project-info \
                    --llm-review --verbose
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

# Allow running from project root without installing the package
sys.path.insert(0, str(Path(__file__).parent))

# Load environment variables from .env file
from llm.env_loader import load_env
load_env()

from parser    import parse_aspx, parse_codebehind, parse_biz
from generator import generate_angular, generate_springboot
from report.migration_report import generate_report


# ─── Helpers ──────────────────────────────────────────────────────────────────

def _write_text(content: str, path: Path) -> None:
    path.write_text(content, encoding="utf-8")


def _write_json(data: dict, path: Path) -> None:
    path.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")


def _log(msg: str, verbose: bool) -> None:
    if verbose:
        print(f"  {msg}")


# ─── Core conversion logic ────────────────────────────────────────────────────

def run_conversion(
    aspx_file:    str,
    cs_file:      str,
    biz_file:     str | None,
    registry_path: str,
    output_dir:   str,
    package:      str  = "com.example",
    llm_review:   bool = False,
    verbose:      bool = False,
) -> dict:
    """
    Run the full conversion pipeline and return a results dict.

    Stages:
      1. Parse ASPX markup
      2. Parse code-behind
      3. Parse BIZ layer  (optional)
      4. Generate Angular component
      5. Generate Spring Boot files  (optional, requires BIZ)
      6. AI review of Angular component  (optional, requires ANTHROPIC_API_KEY)
      7. Generate migration report
    """
    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)

    # ── 1: Parse ASPX ────────────────────────────────────────────────────────
    print(f"[1/5] Parsing ASPX         : {aspx_file}")
    aspx_data = parse_aspx(aspx_file)
    _write_json(aspx_data, out / "debug_aspx.json")
    _log(f"Leadsoft controls : {len(aspx_data.get('leadsoft_controls', []))}", verbose)
    _log(f"ASP controls      : {len(aspx_data.get('asp_controls', []))}", verbose)

    # ── 2: Parse code-behind ─────────────────────────────────────────────────
    print(f"[2/5] Parsing code-behind  : {cs_file}")
    codebehind_data = parse_codebehind(cs_file)
    _write_json(codebehind_data, out / "debug_codebehind.json")
    _log(f"Event handlers    : {len(codebehind_data.get('event_handlers', []))}", verbose)

    # ── 3: Parse BIZ layer ───────────────────────────────────────────────────
    biz_data = None
    if biz_file:
        print(f"[3/5] Parsing BIZ layer    : {biz_file}")
        biz_data = parse_biz(biz_file)
        _write_json(biz_data, out / "debug_biz.json")
        _log(f"Service methods   : {len(biz_data.get('service_methods', []))}", verbose)
    else:
        print("[3/5] BIZ file not provided — skipping Spring Boot generation")

    # ── 4: Generate Angular ──────────────────────────────────────────────────
    print("[4/5] Generating Angular component")
    angular_result = generate_angular(aspx_data, codebehind_data, registry_path, biz_data)

    comp_name  = angular_result["component_name"]
    ts_path    = out / f"{comp_name}.component.ts"
    html_path  = out / f"{comp_name}.component.html"
    _write_text(angular_result["ts_file"],   ts_path)
    _write_text(angular_result["html_file"], html_path)

    s = angular_result["summary"]
    _log(f"Component         : {comp_name}Component", verbose)
    _log(f"Selector          : <{angular_result['selector']}>", verbose)
    _log(f"Form fields       : {s.get('form_fields', 0)}", verbose)
    _log(f"Grids             : {s.get('grids', 0)}", verbose)
    _log(f"Manual review     : {s.get('manual_review', 0)}", verbose)

    # ── 5: Generate Spring Boot ──────────────────────────────────────────────
    springboot_result = None
    if biz_data:
        java_dir = out / "java"
        java_dir.mkdir(exist_ok=True)

        springboot_result = generate_springboot(biz_data, package)

        dto_name  = springboot_result["dto_class"]
        svc_name  = springboot_result["service_class"]
        ctrl_name = springboot_result["controller_class"]

        _write_text(springboot_result["dto_file"],        java_dir / f"{dto_name}.java")
        _write_text(springboot_result["controller_file"], java_dir / f"{ctrl_name}.java")
        _write_text(springboot_result["service_file"],    java_dir / f"{svc_name}.java")

        _log(f"DTO               : {dto_name}.java", verbose)
        _log(f"Service           : {svc_name}.java", verbose)
        _log(f"Controller        : {ctrl_name}.java", verbose)
        _log(f"Endpoints         : {springboot_result['summary']['endpoints']}", verbose)

    # ── 6: Optional LLM review ───────────────────────────────────────────────
    llm_review_result = None
    if llm_review:
        print("[4.5/5] Running AI component review")
        try:
            from llm.claude_client import review_angular_component
            llm_review_result = review_angular_component(
                angular_result["ts_file"],
                angular_result["html_file"],
                aspx_data,
                registry_path,
            )
            if llm_review_result.get("error"):
                print(f"  WARNING: LLM review error — {llm_review_result['error']}")
            else:
                _log(
                    f"LLM confidence    : {llm_review_result.get('confidence', '?')}/100  "
                    f"issues={len(llm_review_result.get('issues', []))}",
                    verbose,
                )
        except ImportError as exc:
            print(f"  WARNING: LLM review skipped — {exc}")

    # ── 7: Generate report ───────────────────────────────────────────────────
    print("[5/5] Generating migration report")
    report_path = generate_report(
        aspx_data,
        codebehind_data,
        biz_data,
        angular_result,
        springboot_result,
        llm_review=llm_review_result,
        output_dir=output_dir,
    )

    # ── Summary ───────────────────────────────────────────────────────────────
    manual_count = len(angular_result.get("manual_review_items", []))

    print()
    print("=" * 62)
    print("  CONVERSION COMPLETE")
    print("=" * 62)
    print(f"  Output dir       : {output_dir}")
    print(f"  Component        : {comp_name}Component")
    print(f"  Selector         : <{angular_result['selector']}>")
    print(f"  Controls mapped  : {s.get('form_fields',0)+s.get('grids',0)+s.get('signals',0)+s.get('buttons',0)}"
          f" / {s.get('form_fields',0)+s.get('grids',0)+s.get('signals',0)+s.get('buttons',0)+s.get('manual_review',0)}")
    print(f"  Manual review    : {manual_count} item(s)")
    if springboot_result:
        print(f"  REST endpoints   : {springboot_result['summary']['endpoints']}")
    if llm_review_result and not llm_review_result.get("error"):
        print(f"  AI confidence    : {llm_review_result.get('confidence', '?')}/100")
    print(f"  Report           : {report_path}")
    print("=" * 62)

    return {
        "aspx_data":          aspx_data,
        "codebehind_data":    codebehind_data,
        "biz_data":           biz_data,
        "angular_result":     angular_result,
        "springboot_result":  springboot_result,
        "llm_review":         llm_review_result,
        "report_path":        report_path,
        "output_dir":         output_dir,
    }


# ─── CLI ──────────────────────────────────────────────────────────────────────

def _build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="convert.py",
        description="Convert a .NET WebForms page to Angular 20 + Spring Boot",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""\
Examples
--------
# Angular only
python convert.py --aspx ProjectInfoUI.aspx --cs ProjectInfoUI.aspx.cs \\
                  --registry converter/mapping/mapping_registry.yaml

# Full conversion
python convert.py --aspx ProjectInfoUI.aspx --cs ProjectInfoUI.aspx.cs \\
                  --biz ClsProjectInformation.cs \\
                  --registry converter/mapping/mapping_registry.yaml \\
                  --package com.bankultimus.projectinfo \\
                  --output ./generated/project-info

# With AI review (requires ANTHROPIC_API_KEY in environment)
python convert.py --aspx ... --cs ... --biz ... --registry ... --llm-review
""",
    )
    p.add_argument("--aspx",     required=True,
                   help="Path to the .aspx markup file")
    p.add_argument("--cs",       required=True,
                   help="Path to the .aspx.cs code-behind file")
    p.add_argument("--biz",      default=None,
                   help="Path to the BIZ class .cs file (enables Spring Boot generation)")
    p.add_argument("--registry",
                   default="converter/mapping/mapping_registry.yaml",
                   help="Path to mapping_registry.yaml  (default: converter/mapping/mapping_registry.yaml)")
    p.add_argument("--output",   default="./output",
                   help="Output directory  (default: ./output)")
    p.add_argument("--package",  default="com.example",
                   help="Java base package for Spring Boot files  (default: com.example)")
    p.add_argument("--llm-review", action="store_true",
                   help="Run AI review of generated Angular component (requires ANTHROPIC_API_KEY)")
    p.add_argument("--verbose", "-v", action="store_true",
                   help="Print detailed progress")
    return p


def main() -> None:
    args = _build_parser().parse_args()

    # Validate required inputs
    for label, path in [("--aspx", args.aspx), ("--cs", args.cs)]:
        if not Path(path).exists():
            print(f"ERROR: {label} file not found: {path}", file=sys.stderr)
            sys.exit(1)

    if args.biz and not Path(args.biz).exists():
        print(f"ERROR: --biz file not found: {args.biz}", file=sys.stderr)
        sys.exit(1)

    if not Path(args.registry).exists():
        print(
            f"WARNING: Registry not found at {args.registry} — controls will be flagged for manual review",
            file=sys.stderr,
        )

    run_conversion(
        aspx_file=args.aspx,
        cs_file=args.cs,
        biz_file=args.biz,
        registry_path=args.registry,
        output_dir=args.output,
        package=args.package,
        llm_review=args.llm_review,
        verbose=args.verbose,
    )


if __name__ == "__main__":
    main()
