# LLM Setup Guide — Claude vs. Gemini

This guide explains how to set up and use the LLM integration for AI-powered code review (`--llm-review`).

---

## Quick Comparison

| Feature | Claude (Anthropic) | Gemini (Google) |
|---------|-------------------|-----------------|
| Free Tier | No (subscription required) | Yes, generous free limits |
| Cost | ~$3 per 1M input tokens | Free tier / ~$0.075 per 1M input tokens |
| Model | claude-sonnet-4-6 | gemini-2.5-flash |
| Prompt Caching | Yes (reduces costs) | No |
| Setup Difficulty | Easy | Easy |
| **Recommended** | For production | For development/testing |

---

## Setup Instructions

### Option A: Use Google Gemini (Recommended for Free Tier)

1. **Get your API key:**
   - Visit https://ai.google.dev/
   - Sign in with your Google account
   - Click "Get API Key" or "Create API Key"
   - Copy the key

2. **Add to .env file:**
   ```env
   LLM_PROVIDER=gemini
   GEMINI_API_KEY=your_key_here
   ```

3. **Install dependencies:**
   ```bash
   pip install google-generativeai
   ```

4. **Test it:**
   ```bash
   python convert.py \
     --aspx converter/parser/tests/ProjectInfoUI.aspx \
     --cs "converter/parser/tests/ProjectInfoUI.aspx.cs" \
     --biz converter/parser/tests/ClsProjectInformation.cs \
     --registry converter/mapping/mapping_registry.yaml \
     --output ./generated/project-info \
     --llm-review
   ```

### Option B: Use Anthropic Claude

1. **Get your API key:**
   - Visit https://console.anthropic.com/
   - Sign up for a subscription
   - Go to API Keys section
   - Create and copy your key

2. **Add to .env file:**
   ```env
   LLM_PROVIDER=claude
   ANTHROPIC_API_KEY=sk-ant-...
   ```

3. **Install dependencies:**
   ```bash
   pip install anthropic
   ```

4. **Test it:**
   ```bash
   python convert.py \
     --aspx converter/parser/tests/ProjectInfoUI.aspx \
     --cs "converter/parser/tests/ProjectInfoUI.aspx.cs" \
     --biz converter/parser/tests/ClsProjectInformation.cs \
     --registry converter/mapping/mapping_registry.yaml \
     --output ./generated/project-info \
     --llm-review
   ```

---

## .env File Reference

### Complete Example

```env
# LLM Provider (required if using --llm-review)
# Options: "claude" or "gemini"
LLM_PROVIDER=gemini

# Google Gemini API key
GEMINI_API_KEY=your_gemini_key_here

# Anthropic Claude API key
ANTHROPIC_API_KEY=your_anthropic_key_here
```

### Location

The `.env` file must be in the **project root** directory:

```
converter-project/
├── .env                    ← HERE
├── converter/
│   ├── convert.py
│   ├── llm/
│   │   ├── __init__.py
│   │   ├── claude_client.py
│   │   ├── gemini_client.py
│   │   └── env_loader.py
│   └── ...
└── ...
```

---

## Switching Providers

To switch from Gemini to Claude (or vice versa):

1. Edit `.env` and change `LLM_PROVIDER`:
   ```env
   LLM_PROVIDER=claude    # was: gemini
   ```

2. That's it! The code will automatically load the correct client on next run.

---

## Troubleshooting

### "GEMINI_API_KEY not set"

```
ValueError: GEMINI_API_KEY environment variable not set.
Please set it in .env or export it.
```

**Solution:** Add your key to `.env`:
```env
GEMINI_API_KEY=your_actual_key_here
```

### "ModuleNotFoundError: No module named 'google.generativeai'"

**Solution:** Install the package:
```bash
pip install google-generativeai
```

### "ModuleNotFoundError: No module named 'anthropic'"

**Solution:** Install the package:
```bash
pip install anthropic
```

### API returns 401/403 errors

- **Gemini:** Check your key at https://ai.google.dev/ (verify it's not deactivated)
- **Claude:** Check your key at https://console.anthropic.com/ (verify subscription is active)

### .env file not loading

- Ensure `.env` is in the **project root**, not inside `converter/`
- Restart your Python environment if running in an IDE
- Check for typos in `LLM_PROVIDER` (must be exactly "claude" or "gemini")

---

## Environment Variable Priority

Settings are loaded in this order (later ones override):

1. Default: Claude
2. `.env` file values
3. OS environment variables (highest priority)

**Example:** Even if `.env` says Gemini, you can override it:
```bash
set LLM_PROVIDER=claude       # Windows
export LLM_PROVIDER=claude    # Mac/Linux
```

---

## API Usage Monitoring

### Gemini (Google)

Monitor your free tier usage at: https://console.cloud.google.com/

### Claude (Anthropic)

Monitor your usage and costs at: https://console.anthropic.com/account/usage

---

## Advanced: Direct Module Import

If you want to use the LLM clients directly in your Python code:

```python
from converter.llm.env_loader import load_env
load_env()  # Load .env file

# Automatically uses the provider from LLM_PROVIDER
from converter.llm import translate_event_handler, review_angular_component

# Or explicitly import a specific provider:
from converter.llm.gemini_client import review_angular_component
# or
from converter.llm.claude_client import review_angular_component
```

---

## Security Notes

- **Never commit `.env`** — add it to `.gitignore`
- **Keep API keys secret** — treat them like passwords
- **Rotate keys** if accidentally exposed
- **Use different keys** for development vs. production
