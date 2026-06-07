# Design Audit Agent — Agent 1, Level 1

An autonomous UI/UX design audit agent powered by Claude Vision. Upload a screenshot and receive structured JSON findings across five design principles.

## What It Does

- Accepts PNG, JPG, or WebP screenshots
- Evaluates against: Visual Hierarchy, Contrast (WCAG AA), Spacing, Alignment, Consistency
- Returns structured JSON with severity, location, confidence score, and specific recommendations
- Zero hallucinations — every finding references something visible in the image

## Setup

```bash
# 1. Install dependencies
pip install -r requirements.txt

# 2. Set your Anthropic API key in .env or environment
export ANTHROPIC_API_KEY=sk-ant-...

# 3. Run the server
python main.py
```

Then open http://localhost:8000 in your browser and upload any screenshot.

## API

### POST /audit
Upload an image and get a design audit report.

**Request:** multipart/form-data with `file` field (PNG/JPG/WebP, max 10MB)

**Response:**
```json
{
  "findings": [
    {
      "principle": "Contrast",
      "location": "top navigation bar, right side",
      "severity": "high",
      "confidence": 88,
      "user_impact": "Text is difficult to read for users with low vision",
      "recommendation": "Increase text color from #999 to #555 to meet WCAG AA 4.5:1 ratio"
    }
  ],
  "summary": "Overall assessment of the UI...",
  "overall_severity": "high",
  "scan_meta": {
    "model": "claude-opus-4-5",
    "findings_count": 4,
    "timestamp": "2026-06-06T10:00:00Z"
  }
}
```

### GET /health
Check if the server and API key are configured correctly.

## Architecture Decisions

- **Single file design** — kept simple for Level 1; easy to extend
- **Retry logic** — retries on JSON parse failure and API timeout (max 2 retries)
- **Pydantic validation** — every finding is validated before returning; bad output from Claude is caught and surfaced
- **No mocking** — all calls hit real Claude API, all findings must be verifiable

## Trade-offs

- Model responses can vary; prompt is tuned to minimize vague findings
- Confidence scores are Claude's self-assessment — treat < 70% findings with extra scrutiny
- No image preprocessing (resize, crop) — large images may cost more tokens
- Level 2 (before/after comparison) not implemented yet

## Files

```
main.py          — FastAPI app + Claude agent logic
index.html       — Browser UI for testing
requirements.txt — Python dependencies
README.md        — This file
.env             — Environment variables configuration
```
