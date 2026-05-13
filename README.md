# Converter — How to Run

Converts a single .NET WebForms page (Leadsoft.UI) into Angular 20 + Spring Boot files.

---

## Prerequisites

```bash
# For Gemini (Google) LLM support (recommended for free tier)
pip install google-generativeai

# For Claude (Anthropic) LLM support
pip install anthropic

# Both are optional - required only for --llm-review
```

No other dependencies. Python 3.10+ required (uses `X | Y` union type hints).

---

## Setup: Configure API Keys

### Option 1: Using .env file (Recommended)

Create/edit the `.env` file in the project root:

```env
# Choose your LLM provider: "claude" or "gemini"
LLM_PROVIDER=gemini

# Google Gemini API key (free tier available)
# Get it from: https://ai.google.dev/
GEMINI_API_KEY=your_gemini_api_key_here

# Anthropic Claude API key (subscription required)
# Get it from: https://console.anthropic.com/
ANTHROPIC_API_KEY=your_anthropic_api_key_here
```

### Option 2: Environment Variables

Set environment variables directly (overrides .env):

```bash
# Windows
set LLM_PROVIDER=gemini
set GEMINI_API_KEY=your_gemini_api_key_here

# Mac/Linux
export LLM_PROVIDER=gemini
export GEMINI_API_KEY=your_gemini_api_key_here
```

---

## Quick Start

Run from the **project root** (`converter-project/`), not from inside `converter/`.

### Angular only (no BIZ file)

```bash
python convert.py \
  --aspx  path/to/PageName.aspx \
  --cs    path/to/PageName.aspx.cs \
  --registry converter/mapping/mapping_registry.yaml \
  --output   ./output/page-name
```

### Full conversion (Angular + Spring Boot)

```bash
python convert.py \
  --aspx  path/to/PageName.aspx \
  --cs    path/to/PageName.aspx.cs \
  --biz   path/to/ClsPageName.cs \
  --registry converter/mapping/mapping_registry.yaml \
  --package  com.bankultimus.yourmodule \
  --output   ./output/page-name
```

### With AI review (requires API key in .env or environment)

```bash
python convert.py \
  --aspx  path/to/PageName.aspx \
  --cs    path/to/PageName.aspx.cs \
  --biz   path/to/ClsPageName.cs \
  --registry converter/mapping/mapping_registry.yaml \
  --package  com.bankultimus.yourmodule \
  --output   ./output/page-name \
  --llm-review
```

The converter will automatically use the LLM provider specified in `.env` or `LLM_PROVIDER` environment variable (defaults to "claude").

---

## Test Run (ProjectInfo sample)

The `converter/parser/tests/` directory has a complete sample page. Run this to verify everything works:

```bash
python convert.py \
  --aspx     converter/parser/tests/ProjectInfoUI.aspx \
  --cs       "converter/parser/tests/ProjectInfoUI.aspx.cs" \
  --biz      converter/parser/tests/ClsProjectInformation.cs \
  --registry converter/mapping/mapping_registry.yaml \
  --package  com.bankultimus.projectinfo \
  --output   ./generated/project-info \
  --verbose
```

Expected output:

```
[1/5] Parsing ASPX         : ...
[2/5] Parsing code-behind  : ...
[3/5] Parsing BIZ layer    : ...
[4/5] Generating Angular component
[5/5] Generating migration report

==============================================================
  CONVERSION COMPLETE
==============================================================
  Output dir       : ./generated/project-info
  Component        : ProjectInfoComponentComponent
  Selector         : <app-project-info>
  Controls mapped  : 10 / 10
  Manual review    : 0 item(s)
  REST endpoints   : 5
  Report           : generated\project-info\ProjectInfoUI_migration_report.md
==============================================================
```

---

## CLI Flags

| Flag | Required | Default | Description |
|------|----------|---------|-------------|
| `--aspx` | Yes | — | Path to the `.aspx` markup file |
| `--cs` | Yes | — | Path to the `.aspx.cs` code-behind file |
| `--biz` | No | — | Path to the `Cls*.cs` BIZ class (enables Spring Boot output) |
| `--registry` | No | `converter/mapping/mapping_registry.yaml` | Control mapping dictionary |
| `--package` | No | `com.example` | Java package for Spring Boot files |
| `--output` | No | `./output` | Directory to write all generated files |
| `--llm-review` | No | off | Run AI review via Claude API (needs `ANTHROPIC_API_KEY`) |
| `--verbose` / `-v` | No | off | Print per-step detail |

---

## Output Files

All files are written to `--output`. Given `--biz`, Java files go into a `java/` subdirectory.

```
output/
├── PageName.component.ts          Angular standalone component
├── PageName.component.html        Angular template
├── java/
│   ├── PageName.java              @Data Lombok DTO
│   ├── PageNameController.java    @RestController
│   └── PageNameService.java       @Service (SimpleJdbcCall)
├── ClassName_migration_report.md  Markdown handoff report
├── debug_aspx.json                Parser debug output
├── debug_codebehind.json
└── debug_biz.json
```

---

## Running Individual Modules

Each module can also be run standalone.

### ASPX parser

```bash
python -m converter.parser.aspx_parser path/to/Page.aspx > out.json
# or
python converter/parser/aspx_parser.py path/to/Page.aspx
```

### Code-behind parser

```bash
python converter/parser/codebehind_parser.py path/to/Page.aspx.cs
```

### BIZ parser

```bash
python converter/parser/biz_parser.py path/to/ClsPage.cs
```

### Angular generator

```bash
python converter/generator/angular_generator.py \
  aspx.json codebehind.json converter/mapping/mapping_registry.yaml [output_dir]
```

### Spring Boot generator

```bash
python converter/generator/springboot_generator.py \
  biz.json [output_dir] [com.example.package]
```

### AI review (Claude)

```bash
python converter/llm/claude_client.py review \
  PageName.component.ts \
  PageName.component.html \
  aspx.json \
  converter/mapping/mapping_registry.yaml
```

---

## What Gets Generated

### Angular component
- Standalone `@Component` with `inject()`, `signal<T>()`, `FormBuilder`
- `microfont-poc` selectors (`app-input-text-box`, `app-select`, `app-grid`, etc.)
- Event handler stubs wired to `(click)` / `(valueChange)` bindings
- `<!-- TODO: manual review -->` comments for any unmapped controls

### Spring Boot scaffold
- `@Data` Lombok DTO — one field per stored procedure parameter
- `@RestController` — HTTP verbs inferred from method names (Save→POST, Update→PUT, Delete→DELETE, Get→GET)
- `@Service` — `SimpleJdbcCall` per stored procedure; session params (`USER_ID`, `BRANCH_ID`) become `@RequestHeader`

### Migration report
- Confidence score (0–100)
- Control mapping table (mapped vs manual review)
- REST endpoint table with HTTP verb, path, and SP name
- Event handler status
- Manual review checklist
- AI review notes (if `--llm-review` was used)
