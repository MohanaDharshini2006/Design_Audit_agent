# Design Audit Agent

An AI-powered design audit system with three levels — single image audit, before/after comparison, and autonomous Shopify regression scanning.

Built with Groq Vision API (Llama 4 Scout), FastAPI, and Selenium.

![Python](https://img.shields.io/badge/Python-3.10+-blue) ![FastAPI](https://img.shields.io/badge/FastAPI-0.100+-green) ![Groq](https://img.shields.io/badge/Groq-Vision_API-orange)

---

## What It Does

| Level | Name | What It Does |
|---|---|---|
| Level 1 | Design Audit | Upload a screenshot → get structured design findings |
| Level 2 | Before & After Comparison | Upload two screenshots → get a visual regression report |
| Level 3 | Autonomous Regression Scan | Point it at your Shopify store → it scans automatically |

---

## Features

- Evaluates designs against 5 principles: Visual Hierarchy, Contrast (WCAG AA), Spacing, Alignment, Consistency
- Severity ratings: critical / high / medium / low / info
- Confidence score per finding (0–100)
- Accessibility regression detection with contrast ratio analysis
- Pixel-level diff using Pillow ImageChops
- Background job system with real-time status polling
- JSON + HTML report generation
- Pydantic validation on every AI response
- Retry logic for transient API failures

---

## Project Structure

```
Design Audit Agent/
├── main.py              # FastAPI app + all API endpoints
├── agent_level3.py      # Selenium browser automation + regression logic
├── index.html           # Home page
├── level1.html          # Level 1 audit UI
├── level2.html          # Level 2 comparison UI
├── level3.html          # Level 3 scan UI
├── config.json          # Shopify store config (pages, viewport, paths)
├── requirements.txt     # Python dependencies
├── .env                 # API keys (not committed)
├── baselines/           # Baseline screenshots (auto-created)
└── reports/             # Generated reports (auto-created)
```

---

## Setup

### 1. Clone the repo

```bash
git clone https://github.com/yourusername/design-audit-agent.git
cd design-audit-agent
```

### 2. Create virtual environment

```bash
python -m venv .venv

# Windows
.venv\Scripts\Activate.ps1

# Mac/Linux
source .venv/bin/activate
```

### 3. Install dependencies

```bash
pip install -r requirements.txt
```

### 4. Set up environment variables

Create a `.env` file in the root folder:

```env
GROQ_API_KEY=gsk_your_groq_api_key_here
SHOPIFY_STORE_PASSWORD=your_store_password
```

Get your Groq API key at [console.groq.com/keys](https://console.groq.com/keys)

### 5. Configure your Shopify store

Edit `config.json`:

```json
{
  "target_url": "https://your-store.myshopify.com",
  "store_password_selector": "input#password",
  "store_submit_selector": "button[type='submit']",
  "pages": [
    {"name": "home", "url": "/", "scroll_position": 0},
    {"name": "collections", "url": "/collections/all", "scroll_position": 0},
    {"name": "cart", "url": "/cart", "scroll_position": 0}
  ],
  "viewport": {"width": 1280, "height": 800},
  "baseline_dir": "baselines/",
  "reports_dir": "reports/"
}
```

### 6. Run the server

```bash
python main.py
```

Open [http://127.0.0.1:8000](http://127.0.0.1:8000) in your browser.

---

## API Endpoints

| Method | Endpoint | Description |
|---|---|---|
| POST | `/audit` | Single image design audit |
| POST | `/compare` | Before/after image comparison |
| POST | `/scan` | Start autonomous Level 3 scan |
| GET | `/scan/{job_id}` | Poll scan status and get report |
| POST | `/baseline/refresh` | Refresh baseline screenshots |
| GET | `/reports` | List all past reports |
| GET | `/health` | Check server and API key status |

---

## How Each Level Works

### Level 1 — Design Audit

1. Upload a PNG, JPG, or WebP screenshot (max 10MB)
2. Click **Run Design Audit**
3. The agent sends the image to Groq Vision
4. Returns 3–8 findings with severity, location, impact, and recommendation

### Level 2 — Before & After Comparison

1. Upload baseline image (before) and current image (after)
2. Click **Run Comparison**
3. Agent identifies minimum 5 visible differences
4. Each difference is classified as improvement / regression / neutral
5. Overall verdict: Net Improvement, Net Regression, or Mixed

### Level 3 — Autonomous Regression Scan

1. Click **Run Level 3 Scan**
2. Agent launches headless Chrome via Selenium
3. Navigates to each configured page
4. First run → saves baseline screenshots
5. Subsequent runs → compares against baseline using pixel diff
6. Changed regions sent to Groq Vision for analysis
7. Generates JSON + HTML report

---

## Tech Stack

| Layer | Technology |
|---|---|
| Backend | Python, FastAPI, Uvicorn |
| AI Model | Groq Vision API — Llama 4 Scout 17B |
| Browser Automation | Selenium, ChromeDriver, webdriver-manager |
| Image Diffing | Pillow (ImageChops) |
| Data Validation | Pydantic |
| Frontend | HTML, CSS, Vanilla JavaScript |
| Environment | python-dotenv |

---

## Requirements

```
fastapi
uvicorn
python-dotenv
pillow
selenium
webdriver-manager
groq
pydantic
aiofiles
requests
```

---

## Environment Variables

| Variable | Description |
|---|---|
| `GROQ_API_KEY` | Your Groq API key from console.groq.com |
| `SHOPIFY_STORE_PASSWORD` | Password for your Shopify development store |

---

## Notes

- Level 3 requires Google Chrome to be installed on your machine
- ChromeDriver is downloaded automatically by webdriver-manager
- Baseline screenshots are stored in the `baselines/` folder
- Reports are stored in the `reports/` folder
- Both folders are created automatically on first run
- Full scan of 3 pages completes in under 3 minutes

---

## Demo

The system was tested against a live Shopify development store scanning three pages: homepage, collections, and cart. After making a visible color scheme change in the Shopify theme editor, the Level 3 scanner correctly detected the header change as a regression with pixel diff percentage and AI-generated analysis of what changed.

---

## License

MIT
