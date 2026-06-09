from dotenv import load_dotenv
load_dotenv()

import base64
import io
import json
import logging
import os
import time
from pathlib import Path
from typing import Callable

from groq import Groq
from PIL import Image, ImageChops
from selenium import webdriver
from selenium.webdriver.chrome.service import Service
from selenium.webdriver.chrome.options import Options
from selenium.webdriver.common.by import By
from selenium.webdriver.support.ui import WebDriverWait
from selenium.webdriver.support import expected_conditions as EC
from webdriver_manager.chrome import ChromeDriverManager
log = logging.getLogger(__name__)
log.setLevel(logging.INFO)

MODEL = "meta-llama/llama-4-scout-17b-16e-instruct"


class ShopifyRegressionScanner:
    def __init__(self, config_path: str = "config.json"):
        self.config_path = Path(config_path)
        self.config = self.load_config()
        self.api_key = os.getenv("GROQ_API_KEY", "")
        self.password = os.getenv("SHOPIFY_STORE_PASSWORD", "")
        self.ensure_directories()

    def load_config(self) -> dict:
        if not self.config_path.exists():
            raise FileNotFoundError(f"Missing config file: {self.config_path}")

        raw = json.loads(self.config_path.read_text(encoding="utf-8"))
        required = [
            "target_url",
            "store_password_selector",
            "store_submit_selector",
            "pages",
            "viewport",
            "baseline_dir",
            "reports_dir",
        ]
        for key in required:
            if key not in raw:
                raise ValueError(f"config.json missing required key: {key}")

        return raw

    def ensure_directories(self):
        Path(self.config["baseline_dir"]).mkdir(parents=True, exist_ok=True)
        Path(self.config.get("screenshots_dir", "screenshots/")).mkdir(parents=True, exist_ok=True)
        Path(self.config["reports_dir"]).mkdir(parents=True, exist_ok=True)

    def create_browser(self) -> webdriver.Chrome:
        options = Options()
        options.add_argument("--headless")
        options.add_argument(
            f"--window-size={self.config['viewport']['width']},{self.config['viewport']['height']}"
        )
        options.add_argument("--no-sandbox")
        options.add_argument("--disable-dev-shm-usage")
        options.add_argument("--disable-gpu")
        options.add_argument(
            "user-agent=Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"
        )

        service = Service(ChromeDriverManager().install())
        driver = webdriver.Chrome(service=service, options=options)
        driver.set_page_load_timeout(30)
        return driver

    def handle_password_page(self, driver: webdriver.Chrome):
        if "/password" not in driver.current_url:
            return

        if not self.password:
            raise ValueError(
                "SHOPIFY_STORE_PASSWORD must be set in .env for password-protected stores."
            )

        log.info("Password page detected, submitting store password.")
        password_input = WebDriverWait(driver, 10).until(
            EC.presence_of_element_located(
                (By.CSS_SELECTOR, self.config["store_password_selector"])
            )
        )
        password_input.clear()
        password_input.send_keys(self.password)

        submit_button = driver.find_element(By.CSS_SELECTOR, self.config["store_submit_selector"])
        submit_button.click()
        WebDriverWait(driver, 20).until(lambda d: "/password" not in d.current_url)
        time.sleep(2)

    def capture_page(self, driver: webdriver.Chrome, page: dict) -> bytes:
        target_url = self.config["target_url"].rstrip("/")
        page_url = page["url"]
        if not page_url.startswith("/"):
            page_url = "/" + page_url

        full_url = f"{target_url}{page_url}"
        log.info(f"Navigating to {full_url}")
        driver.get(full_url)

        # Shopify cart pages may load dynamically even when empty — give extra time
        if "/cart" in page_url:
            log.info("Detected cart page; waiting an extra 3s for dynamic content to load.")
            time.sleep(3)

        if "/password" in driver.current_url:
            self.handle_password_page(driver)

        WebDriverWait(driver, 20).until(
            lambda d: d.execute_script("return document.readyState") == "complete"
        )
        time.sleep(3)
        return driver.get_screenshot_as_png()

    def save_image(self, path: Path, image_bytes: bytes):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(image_bytes)

    def normalize_images(
        self, baseline: Image.Image, current: Image.Image
    ) -> tuple[Image.Image, Image.Image]:
        if baseline.size == current.size:
            return baseline.convert("RGB"), current.convert("RGB")

        width = max(baseline.width, current.width)
        height = max(baseline.height, current.height)
        merged_baseline = Image.new("RGB", (width, height), "#000000")
        merged_current = Image.new("RGB", (width, height), "#000000")
        merged_baseline.paste(baseline.convert("RGB"), (0, 0))
        merged_current.paste(current.convert("RGB"), (0, 0))
        return merged_baseline, merged_current

    def ignore_timestamp_overlay(self, image: Image.Image) -> Image.Image:
        width, height = image.size
        timestamp_region = (
            int(width * 0.7),
            0,
            width,
            int(height * 0.14),
        )
        region = Image.new(
            "RGB",
            (
                timestamp_region[2] - timestamp_region[0],
                timestamp_region[3] - timestamp_region[1],
            ),
            (0, 0, 0),
        )
        image.paste(region, timestamp_region)
        return image

    def compute_diff_percentage(self, baseline_bytes: bytes, current_bytes: bytes) -> float:
        baseline = Image.open(io.BytesIO(baseline_bytes)).convert("RGB")
        current = Image.open(io.BytesIO(current_bytes)).convert("RGB")
        baseline, current = self.normalize_images(baseline, current)
        baseline = self.ignore_timestamp_overlay(baseline)
        current = self.ignore_timestamp_overlay(current)

        diff = ImageChops.difference(baseline, current)
        width, height = diff.size
        pixels = diff.getdata()
        changed_pixels = sum(1 for pixel in pixels if pixel != (0, 0, 0))
        return round((changed_pixels / (width * height)) * 100, 2)

    def extract_json(self, raw_text: str) -> dict:
        if raw_text.startswith("```"):
            parts = raw_text.split("```")
            raw_text = parts[1] if len(parts) > 1 else raw_text
        raw_text = raw_text.strip()
        if raw_text.startswith("json"):
            raw_text = raw_text[4:].strip()

        start = raw_text.find("{")
        end = raw_text.rfind("}") + 1
        if start != -1 and end > start:
            raw_text = raw_text[start:end]

        return json.loads(raw_text)

    def call_groq_regression(
        self,
        baseline_bytes: bytes,
        current_bytes: bytes,
        page_name: str,
    ) -> list[dict]:
        if not self.api_key:
            raise ValueError("GROQ_API_KEY must be set in .env")

        client = Groq(api_key=self.api_key)
        baseline_b64 = base64.standard_b64encode(baseline_bytes).decode("utf-8")
        current_b64 = base64.standard_b64encode(current_bytes).decode("utf-8")

        messages = [
            {
                "role": "system",
                "content": (
                    "You are a senior Shopify visual regression auditor. "
                    "Compare the Baseline screenshot (before) with the Current screenshot (after). "
                    "Return only raw JSON using the requested schema. "
                    "Ignore timestamp overlays in the top-right corner."
                ),
            },
            {
                "role": "user",
                "content": [
                    {
                        "type": "image_url",
                        "image_url": {
                            "url": f"data:image/png;base64,{baseline_b64}",
                        },
                    },
                    {
                        "type": "image_url",
                        "image_url": {
                            "url": f"data:image/png;base64,{current_b64}",
                        },
                    },
                    {
                        "type": "text",
                        "text": (
                            "Analyze what visibly changed on the Shopify page. "
                            "Return a JSON object with an array of findings. "
                            "Each finding must include area, what_changed, direction, severity, confidence, "
                            "ux_impact, false_positive, and a short explanation. "
                            "Use only improvement, regression, or neutral for direction. "
                            "Use only high, medium, or low for severity. "
                            "Do not include any markdown or extra text."
                        ),
                    },
                ],
            },
        ]

        response = client.chat.completions.create(
            model=MODEL,
            messages=messages,
            max_tokens=1600,
            temperature=0.2,
        )

        raw_text = response.choices[0].message.content.strip()
        return self.extract_json(raw_text).get("findings", [])

    def validate_findings(self, findings: list[dict]) -> list[dict]:
        validated = []
        for item in findings:
            if not isinstance(item, dict):
                continue
            required_keys = {
                "area",
                "what_changed",
                "direction",
                "severity",
                "confidence",
                "false_positive",
                "ux_impact",
            }
            if not required_keys.issubset(item.keys()):
                continue
            item["direction"] = item["direction"].lower()
            item["severity"] = item["severity"].lower()
            item["confidence"] = int(item["confidence"])
            item["false_positive"] = bool(item["false_positive"])
            validated.append(item)
        return validated

    def create_html_report(self, report: dict, output_path: Path) -> None:
        rows = []
        for page in report["pages"]:
            badge_class = (
                "badge-regression"
                if page["status"] == "regression"
                else "badge-warning"
                if page["status"] == "warning"
                else "badge-improvement"
            )
            findings_html = ""
            if page["findings"]:
                findings_html = "".join(
                    f"<div class='finding-card { 'regression' if f['direction']=='regression' else 'improvement' if f['direction']=='improvement' else 'neutral'}'>"
                    f"<div class='finding-top'><span class='badge {badge_class}'>{f['direction'].upper()}</span>"
                    f"<span class='principle-tag'>{f['area']}</span></div>"
                    f"<div class='finding-impact'>{f['what_changed']}</div>"
                    f"<div class='finding-rec'>{f['ux_impact']}</div>"
                    f"<div class='finding-rec'>Severity: {f['severity'].upper()} · Confidence: {f['confidence']}%</div>"
                    f"</div>"
                    for f in page["findings"]
                )
            else:
                findings_html = "<div class='finding-card'><div class='finding-impact'>No visual regression findings detected for this page.</div></div>"

            rows.append(
                f"<section class='page-card'>"
                f"<header class='page-card-header'><div><h3>{page['page'].title()}</h3><div class='page-meta'>{page['url']}</div></div>"
                f"<span class='badge {badge_class}'>{page['status']}</span></header>"
                f"<div class='page-summary'>Diff: {page['diff_percentage']}% · {len(page['findings'])} findings</div>"
                f"{findings_html}"
                f"</section>"
            )

        report_html = f"""
<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8" />
<meta name="viewport" content="width=device-width, initial-scale=1.0" />
<title>Shopify Regression Report</title>
<style>
  body {{ background: #0b0c0e; color: #e8eaf0; font-family: Inter, sans-serif; margin:0; padding:24px; }}
  .container {{ max-width: 1100px; margin: 0 auto; }}
  .report-header {{ display:flex; justify-content:space-between; align-items:flex-start; gap:16px; margin-bottom:24px; }}
  h1 {{ font-size: 28px; margin:0; }}
  .summary-card {{ background:#13151a; border:1px solid #22262f; border-radius:18px; padding:24px; margin-bottom:24px; }}
  .badge {{ display:inline-flex; padding:8px 14px; border-radius:999px; font-family:monospace; font-size:12px; text-transform:uppercase; }}
  .badge-regression {{ background:#2d1010; color:#f87171; }}
  .badge-improvement {{ background:#0a2d19; color:#34d399; }}
  .badge-warning {{ background:#352a10; color:#fbbf24; }}
  .page-card {{ background:#13151a; border:1px solid #22262f; border-radius:18px; padding:20px; margin-bottom:18px; }}
  .page-card-header {{ display:flex; align-items:center; justify-content:space-between; gap:12px; margin-bottom:10px; }}
  .page-card-header h3 {{ margin:0; font-size:18px; }}
  .page-meta {{ color:#94a3b8; font-size:13px; margin-top:4px; }}
  .page-summary {{ color:#c0c4cc; font-size:14px; margin-bottom:14px; }}
  .finding-card {{ background:#0f1116; border:1px solid #1f2430; border-radius:14px; padding:16px; margin-bottom:12px; }}
  .finding-top {{ display:flex; align-items:center; gap:10px; flex-wrap:wrap; margin-bottom:10px; }}
  .principle-tag {{ font-family:monospace; font-size:12px; color:#a78bfa; background:#1a1528; border-radius:6px; padding:4px 8px; }}
  .finding-impact {{ color:#d1d5db; margin-bottom:8px; }}
  .finding-rec {{ color:#c0c4cc; font-size:14px; line-height:1.6; }}
</style>
</head>
<body>
<div class="container">
  <div class="report-header">
    <div>
      <h1>Shopify Regression Report</h1>
      <p style="color:#94a3b8; font-size:14px; margin-top:8px;">{report['scan_meta']['pages_scanned']} pages scanned · {report['duration_seconds']:.1f}s elapsed</p>
    </div>
    <span class="badge {'badge-regression' if report['overall_status']=='regression' else 'badge-improvement'}">{report['overall_status']}</span>
  </div>
  <div class="summary-card">
    <p style="margin:0; font-size:15px; line-height:1.8;">{report['summary']}</p>
  </div>
  {''.join(rows)}
</div>
</body>
</html>
"""
        output_path.write_text(report_html, encoding="utf-8")

    def list_reports(self) -> list[dict]:
        reports_dir = Path(self.config["reports_dir"])
        reports = []
        for json_path in sorted(reports_dir.glob("report_*.json"), reverse=True):
            html_path = json_path.with_suffix(".html")
            reports.append(
                {
                    "name": json_path.stem,
                    "json_url": f"/reports/{json_path.name}",
                    "html_url": f"/reports/{html_path.name}" if html_path.exists() else None,
                    "timestamp": time.strftime(
                        "%Y-%m-%d %H:%M:%S", time.localtime(json_path.stat().st_mtime)
                    ),
                }
            )
        return reports

    def run_scan(
        self,
        refresh_baseline: bool = False,
        progress_callback: Callable[[str, int, int], None] | None = None,
    ) -> dict:
        driver = self.create_browser()
        pages_result = []
        start_time = time.time()

        try:
            for index, page in enumerate(self.config["pages"], start=1):
                page_name = page["name"]
                if progress_callback:
                    progress_callback(page_name, index, len(self.config["pages"]))

                current_bytes = self.capture_page(driver, page)
                screenshots_dir = Path(self.config.get("screenshots_dir", "screenshots/"))
                current_path = screenshots_dir / f"{page_name}.png"
                self.save_image(current_path, current_bytes)

                baseline_path = Path(self.config["baseline_dir"]) / f"{page_name}.png"
                if refresh_baseline or not baseline_path.exists():
                    self.save_image(baseline_path, current_bytes)
                    pages_result.append(
                        {
                            "page": page_name,
                            "url": page["url"],
                            "diff_percentage": 0.0,
                            "status": "clean",
                            "findings": [],
                        }
                    )
                    continue

                diff_percentage = self.compute_diff_percentage(baseline_path.read_bytes(), current_bytes)
                findings = []
                status = "clean"

                if diff_percentage > 2.0:
                    try:
                        raw_findings = self.call_groq_regression(
                            baseline_path.read_bytes(), current_bytes, page_name
                        )
                        findings = self.validate_findings(raw_findings)
                    except Exception as exc:
                        log.error(f"Regression classifier failed for {page_name}: {exc}")
                        findings = [
                            {
                                "area": page_name,
                                "what_changed": (
                                    "Visual diff exceeded 2% but the regression classifier failed to provide a structured response."
                                ),
                                "direction": "neutral",
                                "severity": "low",
                                "confidence": 50,
                                "false_positive": False,
                                "ux_impact": (
                                    "The page changed visibly, but the automated classifier could not determine the impact precisely."
                                ),
                            }
                        ]

                    if any(f.get("direction") == "regression" for f in findings):
                        status = "regression"
                    else:
                        status = "warning"

                pages_result.append(
                    {
                        "page": page_name,
                        "url": page["url"],
                        "diff_percentage": diff_percentage,
                        "status": status,
                        "findings": findings,
                    }
                )

            overall_status = "regression" if any(p["status"] == "regression" for p in pages_result) else "clean"
            clean_count = sum(1 for p in pages_result if p["status"] == "clean")
            regression_count = sum(1 for p in pages_result if p["status"] == "regression")
            summary = (
                f"Regression detected on {regression_count} page(s)."
                if regression_count
                else "All Shopify pages scanned cleanly against the current baseline."
            )

            # Calculate duration once and include consistently in the report
            duration_seconds = round(time.time() - start_time, 1)

            timestamp = time.strftime("%Y%m%d_%H%M%S", time.localtime(start_time))
            report = {
                "scan_meta": {
                    "timestamp": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(start_time)),
                    "target_url": self.config["target_url"],
                    "pages_scanned": len(self.config["pages"]),
                    "duration_seconds": duration_seconds,
                },
                # also provide top-level duration_seconds for backwards compatibility
                "duration_seconds": duration_seconds,
                "pages": pages_result,
                "overall_status": overall_status,
                "regression_count": regression_count,
                "clean_count": clean_count,
                "summary": summary,
            }

            report_dir = Path(self.config["reports_dir"])
            json_path = report_dir / f"report_{timestamp}.json"
            html_path = report_dir / f"report_{timestamp}.html"
            json_path.write_text(json.dumps(report, indent=2), encoding="utf-8")
            self.create_html_report(report, html_path)

            return {
                "report": report,
                "json_path": str(json_path),
                "html_path": str(html_path),
            }
        finally:
            driver.quit()


if __name__ == "__main__":
    scanner = ShopifyRegressionScanner()
    print("ShopifyRegressionScanner initialized with pages:", len(scanner.config["pages"]))
