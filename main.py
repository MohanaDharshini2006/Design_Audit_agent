from dotenv import load_dotenv
load_dotenv()

import os
import json
import time
import logging
import base64
from pathlib import Path

from groq import Groq
from fastapi import FastAPI, File, UploadFile, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import HTMLResponse
from pydantic import BaseModel, Field, validator

# ── Logging ──────────────────────────────────────────────────────────────────
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s"
)
log = logging.getLogger(__name__)

# ── Config ───────────────────────────────────────────────────────────────────
API_KEY = os.environ.get("GROQ_API_KEY", "")
ALLOWED_TYPES = {"image/png", "image/jpeg", "image/webp"}
MAX_FILE_SIZE_MB = 10
MODEL = "meta-llama/llama-4-scout-17b-16e-instruct"

# ── Pydantic Models ──────────────────────────────────────────────────────────
class Finding(BaseModel):
    principle: str = Field(..., description="Design principle violated")
    location: str = Field(..., description="Where on the page this issue appears")
    severity: str = Field(..., description="critical / high / medium / low / info")
    confidence: int = Field(..., ge=0, le=100, description="Confidence score 0-100")
    user_impact: str = Field(..., description="How this affects the user")
    recommendation: str = Field(..., description="Specific fix — not vague advice")

    @validator("severity")
    def severity_must_be_valid(cls, v):
        valid = {"critical", "high", "medium", "low", "info"}
        if v.lower() not in valid:
            raise ValueError(f"severity must be one of {valid}")
        return v.lower()

    @validator("principle")
    def principle_must_be_valid(cls, v):
        valid = {"Visual Hierarchy", "Contrast", "Spacing", "Alignment", "Consistency"}
        if v not in valid:
            mapping = {
                "visual hierarchy": "Visual Hierarchy",
                "contrast": "Contrast",
                "wcag": "Contrast",
                "spacing": "Spacing",
                "alignment": "Alignment",
                "consistency": "Consistency",
            }
            normalized = mapping.get(v.lower())
            if not normalized:
                raise ValueError(f"principle must be one of {valid}")
            return normalized
        return v

class AuditReport(BaseModel):
    findings: list[Finding]
    summary: str
    overall_severity: str
    scan_meta: dict

# ── Prompt ───────────────────────────────────────────────────────────────────
SYSTEM_PROMPT = """You are a senior UX/UI design auditor. You evaluate screenshots against five design principles and return a structured JSON report.

## Your Five Evaluation Principles

1. **Visual Hierarchy** — Does the layout guide the user's eye correctly? Is the primary CTA clearly dominant? Are headings, subheadings, and body text visually distinct?

2. **Contrast (WCAG AA)** — Do text elements meet 4.5:1 contrast ratio for normal text, 3:1 for large text? Are interactive elements distinguishable from the background?

3. **Spacing** — Is whitespace used consistently? Are there crowded elements, inconsistent padding, or poor touch targets (minimum 44x44px for tap targets)?

4. **Alignment** — Are elements aligned to a consistent grid? Are there orphaned elements, ragged edges, or inconsistent left-alignment?

5. **Consistency** — Are fonts, colors, button styles, and iconography consistent throughout? Are similar elements styled the same way?

## Output Rules (STRICTLY FOLLOW)

- Return ONLY a raw JSON object — no markdown, no backticks, no explanation before or after
- Identify a MINIMUM of 3 findings, maximum of 8
- Every finding MUST reference something VISIBLE in the image — no assumptions
- Be SPECIFIC: "The Sign Up button uses font-weight 400, same as body text, reducing visual priority" beats "bad hierarchy"
- Severity: critical = accessibility failure or broken UX, high = significant friction, medium = noticeable issue, low = minor polish, info = observation
- Confidence: 95+ for explicit visible issues, 70-90 for inferred issues, below 70 for uncertain

## JSON Schema

{
  "findings": [
    {
      "principle": "one of: Visual Hierarchy | Contrast | Spacing | Alignment | Consistency",
      "location": "specific location e.g. top navigation bar right side",
      "severity": "critical | high | medium | low | info",
      "confidence": 0-100,
      "user_impact": "how this hurts the user experience specifically",
      "recommendation": "precise actionable fix with specific values where possible"
    }
  ],
  "summary": "2-3 sentence overall assessment",
  "overall_severity": "critical | high | medium | low"
}"""

USER_PROMPT = """Audit this UI screenshot against the five design principles.

Return ONLY the JSON object. No preamble, no explanation, no markdown code blocks. Start your response with { and end with }"""

# ── Core Agent ────────────────────────────────────────────────────────────────
def call_groq(image_bytes: bytes, media_type: str, retries: int = 2) -> dict:
    if not API_KEY:
        raise HTTPException(
            status_code=500,
            detail="GROQ_API_KEY not set. Add it to your .env file."
        )

    b64 = base64.standard_b64encode(image_bytes).decode("utf-8")
    client = Groq(api_key=API_KEY)
    raw_text = ""

    for attempt in range(retries + 1):
        try:
            log.info(f"Calling Groq Vision API (attempt {attempt + 1})")

            response = client.chat.completions.create(
                model=MODEL,
                messages=[
                    {
                        "role": "system",
                        "content": SYSTEM_PROMPT
                    },
                    {
                        "role": "user",
                        "content": [
                            {
                                "type": "image_url",
                                "image_url": {
                                    "url": f"data:{media_type};base64,{b64}"
                                }
                            },
                            {
                                "type": "text",
                                "text": USER_PROMPT
                            }
                        ]
                    }
                ],
                max_tokens=2000,
                temperature=0.2,
            )

            raw_text = response.choices[0].message.content.strip()
            log.info(f"Groq responded — {len(raw_text)} chars")

            # Strip markdown fences if present
            if raw_text.startswith("```"):
                parts = raw_text.split("```")
                raw_text = parts[1] if len(parts) > 1 else raw_text
                if raw_text.startswith("json"):
                    raw_text = raw_text[4:]
                raw_text = raw_text.strip()

            # Find JSON boundaries
            start = raw_text.find("{")
            end = raw_text.rfind("}") + 1
            if start != -1 and end > start:
                raw_text = raw_text[start:end]

            parsed = json.loads(raw_text)
            return parsed

        except json.JSONDecodeError as e:
            log.error(f"JSON parse failed on attempt {attempt + 1}: {e}")
            if attempt == retries:
                raise HTTPException(
                    status_code=502,
                    detail=f"Groq returned non-JSON after {retries + 1} attempts. Raw: {raw_text[:200]}"
                )
            time.sleep(1)

        except Exception as e:
            err = str(e)
            log.error(f"Groq API error on attempt {attempt + 1}: {err}")
            if "401" in err or "invalid_api_key" in err.lower():
                raise HTTPException(
                    status_code=401,
                    detail=f"Groq API key invalid: {err}"
                )
            if attempt == retries:
                raise HTTPException(
                    status_code=502,
                    detail=f"Groq API failed after {retries + 1} attempts: {err}"
                )
            time.sleep(2)

def validate_report(raw: dict) -> AuditReport:
    try:
        findings = [Finding(**f) for f in raw.get("findings", [])]
    except Exception as e:
        raise HTTPException(status_code=422, detail=f"Finding validation failed: {e}")

    if len(findings) < 3:
        raise HTTPException(
            status_code=422,
            detail=f"Agent returned only {len(findings)} findings — minimum is 3. Prompt may need tuning."
        )

    return AuditReport(
        findings=findings,
        summary=raw.get("summary", "No summary provided"),
        overall_severity=raw.get("overall_severity", "medium"),
        scan_meta={
            "model": MODEL,
            "findings_count": len(findings),
            "timestamp": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        }
    )

# ── FastAPI App ───────────────────────────────────────────────────────────────
app = FastAPI(
    title="Design Audit Agent",
    description="Production-grade UI/UX audit agent powered by Groq Vision",
    version="1.0.0"
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)

@app.get("/", response_class=HTMLResponse)
async def root():
    index_path = Path("index.html")
    if index_path.exists():
        # encoding="utf-8" fixes Windows cp1252 decode error
        html = index_path.read_text(encoding="utf-8")
    else:
        html = "<h1>Design Audit Agent running. POST /audit with an image.</h1>"
    return HTMLResponse(content=html)

@app.get("/health")
async def health():
    return {
        "status": "ok",
        "api_key_set": bool(API_KEY),
        "model": MODEL,
        "provider": "Groq"
    }

@app.post("/audit")
async def audit(file: UploadFile = File(...)):
    # Validate file type
    if file.content_type not in ALLOWED_TYPES:
        raise HTTPException(
            status_code=415,
            detail=f"Unsupported file type: {file.content_type}. Use PNG, JPG, or WebP."
        )

    image_bytes = await file.read()

    # Validate file size
    size_mb = len(image_bytes) / (1024 * 1024)
    if size_mb > MAX_FILE_SIZE_MB:
        raise HTTPException(
            status_code=413,
            detail=f"Image too large: {size_mb:.1f}MB. Maximum is {MAX_FILE_SIZE_MB}MB."
        )

    if len(image_bytes) < 100:
        raise HTTPException(status_code=400, detail="Image appears to be empty or corrupt.")

    log.info(f"Auditing image: {file.filename} ({size_mb:.2f}MB, {file.content_type})")

    # Call Groq
    raw = call_groq(image_bytes, file.content_type)

    # Validate and structure
    report = validate_report(raw)

    log.info(f"Audit complete: {report.scan_meta['findings_count']} findings, overall={report.overall_severity}")
    return report


if __name__ == "__main__":
    import uvicorn
    uvicorn.run("main:app", host="0.0.0.0", port=8000, reload=True)
