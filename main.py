from dotenv import load_dotenv
load_dotenv()

import os
import json
import time
import logging
import base64
import threading
import traceback
import uuid
from pathlib import Path

from groq import Groq
from fastapi import FastAPI, File, UploadFile, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import HTMLResponse, FileResponse
from pydantic import BaseModel, Field, validator
from agent_level3 import ShopifyRegressionScanner

# ── Logging ──────────────────────────────────────────────────────────────────
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s"
)
log = logging.getLogger(__name__)

# ── Config ───────────────────────────────────────────────────────────────────
BASE_DIR = Path(__file__).resolve().parent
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

class ComparisonDifference(BaseModel):
    area: str = Field(..., description="Area of the UI that changed")
    what_changed: str = Field(..., description="Visible change description")
    direction: str = Field(..., description="improvement / regression / neutral")
    reasoning: str = Field(..., description="Why this is improvement/regression/neutral")
    ux_impact: str = Field(..., description="User experience impact explanation")
    confidence: int = Field(..., ge=0, le=100, description="Confidence score 0-100")
    accessibility_flag: bool = Field(..., description="Whether accessibility is impacted")
    accessibility_detail: str = Field(..., description="Detail of accessibility impact")

    @validator("direction")
    def direction_must_be_valid(cls, v):
        valid = {"improvement", "regression", "neutral"}
        if v.lower() not in valid:
            raise ValueError(f"direction must be one of {valid}")
        return v.lower()

class CompareReport(BaseModel):
    differences: list[ComparisonDifference]
    overall_verdict: str
    improvement_count: int
    regression_count: int
    neutral_count: int
    summary: str

    @validator("overall_verdict")
    def verdict_must_be_valid(cls, v):
        valid = {"Net improvement", "Net regression", "Mixed"}
        if v not in valid:
            raise ValueError(f"overall_verdict must be one of {valid}")
        return v

    @validator("improvement_count", "regression_count", "neutral_count")
    def counts_must_be_non_negative(cls, v):
        if v < 0:
            raise ValueError("counts must be zero or positive")
        return v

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
COMPARE_SYSTEM_PROMPT = """You are a senior UX/UI design auditor specializing in visual regression analysis. Compare two screenshots: first the Baseline (Before) image, then the Current (After) image. Identify a minimum of 5 visible differences and return only raw JSON.

Rules:
- Use hex color values wherever measurable.
- Use pixel measurements where applicable.
- Explicitly flag accessibility regressions.
- Confidence must be an integer from 0-100.
- Direction must be one of improvement / regression / neutral.
- overall_verdict must be Net improvement, Net regression, or Mixed.
- Return ONLY the JSON object. No markdown, no prose, no backticks.

Schema:
{
  "differences": [
    {
      "area": "navigation bar",
      "what_changed": "Background color changed from #1a1a1a to #ffffff",
      "direction": "improvement | regression | neutral",
      "reasoning": "why this is improvement/regression/neutral",
      "ux_impact": "user experience impact explanation",
      "confidence": 85,
      "accessibility_flag": true/false,
      "accessibility_detail": "contrast ratio dropped from 7:1 to 3:1"
    }
  ],
  "overall_verdict": "Net improvement / Net regression / Mixed",
  "improvement_count": 3,
  "regression_count": 2,
  "neutral_count": 1,
  "summary": "Overall comparison summary"
}"""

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


def call_groq(messages: list[dict], retries: int = 2) -> dict:
    if not API_KEY:
        raise HTTPException(
            status_code=500,
            detail="GROQ_API_KEY not set. Add it to your .env file."
        )

    client = Groq(api_key=API_KEY)
    raw_text = ""

    for attempt in range(retries + 1):
        try:
            log.info(f"Calling Groq Vision API (attempt {attempt + 1})")

            response = client.chat.completions.create(
                model=MODEL,
                messages=messages,
                max_tokens=2000,
                temperature=0.2,
            )

            raw_text = response.choices[0].message.content.strip()
            log.info(f"Groq responded — {len(raw_text)} chars")

            if raw_text.startswith("```"):
                parts = raw_text.split("```")
                raw_text = parts[1] if len(parts) > 1 else raw_text
                if raw_text.startswith("json"):
                    raw_text = raw_text[4:]
                raw_text = raw_text.strip()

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


def call_groq_compare(before_bytes: bytes, before_type: str, after_bytes: bytes, after_type: str) -> dict:
    before_b64 = base64.standard_b64encode(before_bytes).decode("utf-8")
    after_b64 = base64.standard_b64encode(after_bytes).decode("utf-8")

    messages = [
        {
            "role": "system",
            "content": COMPARE_SYSTEM_PROMPT
        },
        {
            "role": "user",
            "content": [
                {
                    "type": "image_url",
                    "image_url": {
                        "url": f"data:{before_type};base64,{before_b64}"
                    }
                },
                {
                    "type": "image_url",
                    "image_url": {
                        "url": f"data:{after_type};base64,{after_b64}"
                    }
                },
                {
                    "type": "text",
                    "text": "Compare the Baseline (Before) screenshot with the Current (After) screenshot. Return only the required JSON schema."
                }
            ]
        }
    ]

    return call_groq(messages)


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


def validate_compare_report(raw: dict) -> CompareReport:
    differences = raw.get("differences", [])
    actual_improvements = sum(1 for diff in differences if str(diff.get("direction", "")).lower() == "improvement")
    actual_regressions = sum(1 for diff in differences if str(diff.get("direction", "")).lower() == "regression")
    actual_neutrals = sum(1 for diff in differences if str(diff.get("direction", "")).lower() == "neutral")

    if raw.get("improvement_count") != actual_improvements or raw.get("regression_count") != actual_regressions or raw.get("neutral_count") != actual_neutrals:
        log.warning(
            "Compare counts corrected to actual differences: "
            f"improvements={actual_improvements}, regressions={actual_regressions}, neutral={actual_neutrals} "
            f"(reported was improvement_count={raw.get('improvement_count')}, regression_count={raw.get('regression_count')}, neutral_count={raw.get('neutral_count')})"
        )

    normalized_raw = {
        **raw,
        "improvement_count": actual_improvements,
        "regression_count": actual_regressions,
        "neutral_count": actual_neutrals,
    }

    try:
        report = CompareReport(**normalized_raw)
    except Exception as e:
        raise HTTPException(status_code=422, detail=f"Comparison validation failed: {e}")

    if len(report.differences) < 5:
        raise HTTPException(
            status_code=422,
            detail=f"Agent returned only {len(report.differences)} differences — minimum is 5. Prompt may need tuning."
        )

    assert report.improvement_count == actual_improvements
    assert report.regression_count == actual_regressions
    assert report.neutral_count == actual_neutrals

    return report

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

@app.on_event("startup")
async def startup_event():
    log.info("Starting Design Audit Agent application")
    log.info(f"App file: {Path(__file__).resolve()}")
    log.info(f"Working directory: {Path.cwd()}")
    log.info("Registered routes:")
    for route in app.routes:
        log.info(f"  {route.path} {route.methods}")
    # Startup check for GROQ API key
    if API_KEY:
        try:
            prefix = API_KEY[:8]
        except Exception:
            prefix = "(unavailable)"
        log.info(f"GROQ API key loaded. Prefix: {prefix}")
    else:
        log.error(
            "GROQ_API_KEY not found. Add GROQ_API_KEY to your .env file or environment."
        )
    reports_dir = Path("reports")
    baselines_dir = Path("baselines")
    reports_dir.mkdir(parents=True, exist_ok=True)
    baselines_dir.mkdir(parents=True, exist_ok=True)

try:
    scanner = ShopifyRegressionScanner()
except Exception as e:
    log.error(f"Failed to initialize Level 3 scanner: {e}")
    scanner = None

SCAN_JOBS = {}

def load_html_page(filename: str) -> HTMLResponse:
    file_path = BASE_DIR / filename
    if file_path.exists() and file_path.is_file():
        return HTMLResponse(content=file_path.read_text(encoding="utf-8"))
    raise HTTPException(status_code=404, detail=f"Page not found: {filename}")

@app.get("/", response_class=HTMLResponse)
async def root():
    return load_html_page("index.html")

@app.get("/index.html", response_class=HTMLResponse)
async def index_page():
    return load_html_page("index.html")

@app.get("/level1.html", response_class=HTMLResponse)
async def level1_page():
    return load_html_page("level1.html")

@app.get("/level2.html", response_class=HTMLResponse)
async def level2_page():
    return load_html_page("level2.html")

@app.get("/level3.html", response_class=HTMLResponse)
async def level3_page():
    return load_html_page("level3.html")

@app.get("/health")
async def health():
    return {
        "status": "ok",
        "api_key_set": bool(API_KEY),
        "model": MODEL,
        "provider": "Groq"
    }

@app.get("/debug-instance")
async def debug_instance():
    return {
        "app_file": str(Path(__file__).resolve()),
        "working_directory": str(Path.cwd()),
        "routes": [route.path for route in app.routes],
    }

@app.post("/audit")
async def audit(file: UploadFile = File(None), image: UploadFile = File(None)):
    # Accept either `file` or `image` form field to be resilient to different clients
    upload = file or image
    if upload is None:
        raise HTTPException(status_code=400, detail="No image file provided in the request.")

    # Validate file type
    if upload.content_type not in ALLOWED_TYPES:
        raise HTTPException(
            status_code=415,
            detail=f"Unsupported file type: {upload.content_type}. Use PNG, JPG, or WebP."
        )

    image_bytes = await upload.read()

    # Validate file size
    size_mb = len(image_bytes) / (1024 * 1024)
    if size_mb > MAX_FILE_SIZE_MB:
        raise HTTPException(
            status_code=413,
            detail=f"Image too large: {size_mb:.1f}MB. Maximum is {MAX_FILE_SIZE_MB}MB."
        )

    if len(image_bytes) < 100:
        raise HTTPException(status_code=400, detail="Image appears to be empty or corrupt.")

    log.info(f"Auditing image: {upload.filename} ({size_mb:.2f}MB, {upload.content_type})")

    # Call Groq
    raw = call_groq([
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
                        "url": f"data:{file.content_type};base64,{base64.standard_b64encode(image_bytes).decode('utf-8')}"
                    }
                },
                {
                    "type": "text",
                    "text": USER_PROMPT
                }
            ]
        }
    ])

    # Validate and structure
    report = validate_report(raw)

    log.info(f"Audit complete: {report.scan_meta['findings_count']} findings, overall={report.overall_severity}")
    return report


@app.post("/compare")
async def compare(baseline: UploadFile = File(...), current: UploadFile = File(...)):
    for file in (baseline, current):
        if file.content_type not in ALLOWED_TYPES:
            raise HTTPException(
                status_code=415,
                detail=f"Unsupported file type: {file.content_type}. Use PNG, JPG, or WebP."
            )

    before_bytes = await baseline.read()
    after_bytes = await current.read()

    for file_bytes, name in ((before_bytes, "baseline"), (after_bytes, "current")):
        size_mb = len(file_bytes) / (1024 * 1024)
        if size_mb > MAX_FILE_SIZE_MB:
            raise HTTPException(
                status_code=413,
                detail=f"Image too large ({name}): {size_mb:.1f}MB. Maximum is {MAX_FILE_SIZE_MB}MB."
            )
        if len(file_bytes) < 100:
            raise HTTPException(status_code=400, detail=f"{name.title()} image appears to be empty or corrupt.")

    log.info(f"Comparing images: baseline={baseline.filename} current={current.filename}")
    raw = call_groq_compare(before_bytes, baseline.content_type, after_bytes, current.content_type)
    report = validate_compare_report(raw)

    log.info(f"Compare complete: improvements={report.improvement_count}, regressions={report.regression_count}, neutral={report.neutral_count}")
    return report


def _run_scan_job(job_id: str, refresh_baseline: bool = False):
    job = SCAN_JOBS[job_id]
    job["status"] = "running"
    job["started_at"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    try:
        def progress(page_name: str, index: int, total: int):
            job["current_page"] = f"Scanning page {index} of {total}: {page_name}"

        result = scanner.run_scan(refresh_baseline=refresh_baseline, progress_callback=progress)
        job.update(
            {
                "status": "completed",
                "report": result["report"],
                "json_path": Path(result["json_path"]).name,
                "html_path": Path(result["html_path"]).name,
                "completed_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            }
        )
    except Exception as exc:
        job_error = str(exc) or repr(exc)
        log.error(f"Scan job {job_id} failed: {job_error}", exc_info=True)
        job.update({
            "status": "failed",
            "error": job_error,
            "traceback": traceback.format_exc(),
            "completed_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        })


@app.post("/scan")
async def scan():
    if scanner is None:
        raise HTTPException(status_code=500, detail="Level 3 scanner is not configured.")

    job_id = str(uuid.uuid4())
    SCAN_JOBS[job_id] = {"status": "pending", "current_page": None, "error": None}
    threading.Thread(target=_run_scan_job, args=(job_id, False), daemon=True).start()
    return {"job_id": job_id}


@app.post("/baseline/refresh")
async def refresh_baseline():
    if scanner is None:
        raise HTTPException(status_code=500, detail="Level 3 scanner is not configured.")

    job_id = str(uuid.uuid4())
    SCAN_JOBS[job_id] = {"status": "pending", "current_page": None, "error": None}
    threading.Thread(target=_run_scan_job, args=(job_id, True), daemon=True).start()
    return {"job_id": job_id}


@app.get("/scan/{job_id}")
async def scan_status(job_id: str):
    job = SCAN_JOBS.get(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Job not found")

    result = {
        "job_id": job_id,
        "status": job["status"],
        "current_page": job.get("current_page"),
        "error": job.get("error"),
        "report": job.get("report") if job["status"] == "completed" else None,
        "report_json_url": f"/reports/{job['json_path']}" if job.get("json_path") else None,
        "report_html_url": f"/reports/{job['html_path']}" if job.get("html_path") else None,
    }
    return result


@app.get("/reports")
async def reports():
    if scanner is None:
        log.warning("Level 3 scanner not configured; returning empty report list.")
        return {"reports": []}
    try:
        return {"reports": scanner.list_reports()}
    except Exception as exc:
        log.error(f"Failed to list reports: {exc}")
        return {"reports": []}


@app.get("/reports/{filename}")
async def get_report(filename: str):
    safe_name = Path(filename).name
    report_path = Path(scanner.config["reports_dir"]) / safe_name
    if not report_path.exists() or not report_path.is_file():
        raise HTTPException(status_code=404, detail="Report not found")
    return FileResponse(report_path, media_type="application/octet-stream", filename=safe_name)


if __name__ == "__main__":
    import uvicorn
    uvicorn.run("main:app", host="127.0.0.1", port=8000)
