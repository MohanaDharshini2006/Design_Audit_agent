import os
import sys
from pathlib import Path
from dotenv import load_dotenv
from groq import Groq

# UTF-8 stdout encoding for Windows
if hasattr(sys.stdout, 'reconfigure'):
    sys.stdout.reconfigure(encoding='utf-8')

print("=== 1. PRINT THE KEY BEING USED ===")
# Clear existing env var to force reading from .env
if "GROQ_API_KEY" in os.environ:
    print("Clearing pre-existing GROQ_API_KEY from environment to test fresh load...")
    del os.environ["GROQ_API_KEY"]

# Run load_dotenv() as main.py does
load_dotenv()
api_key = os.environ.get("GROQ_API_KEY", "")
if api_key:
    print(f"Key loaded via load_dotenv(): {api_key[:8]}... (total length: {len(api_key)})")
else:
    print("❌ Key failed to load via load_dotenv() from default path.")

print("\n=== 2. CHECK .env LOADING ===")
# Check if python-dotenv is installed
try:
    import dotenv
    print("✅ python-dotenv is installed.")
except ImportError:
    print("❌ python-dotenv is NOT installed.")

# Check if load_dotenv() is at the top of main.py
main_path = Path("main.py")
if main_path.exists():
    lines = main_path.read_text(encoding="utf-8").splitlines()
    found_load = False
    for idx, line in enumerate(lines[:10]):
        if "load_dotenv()" in line:
            print(f"✅ load_dotenv() call found in main.py on line {idx+1}: '{line.strip()}'")
            found_load = True
            break
    if not found_load:
        print("❌ load_dotenv() NOT found in first 10 lines of main.py.")
else:
    print("❌ main.py does not exist in current directory.")

# Check if .env is in root folder
env_file = Path(".env")
if env_file.exists():
    print(f"✅ .env file is in ROOT folder. Path: {env_file.resolve()}")
else:
    print("❌ .env file NOT found in ROOT folder.")

print("\n=== 3. CHECK .env FILE FORMATTING ===")
if env_file.exists():
    env_content = env_file.read_text(encoding="utf-8")
    lines = env_content.splitlines()
    for idx, line in enumerate(lines):
        if "GROQ_API_KEY" in line:
            print(f"Line {idx+1} content: '{line}'")
            # Check spaces
            parts = line.split("=", 1)
            key_name = parts[0]
            val = parts[1] if len(parts) > 1 else ""
            
            if key_name.endswith(" ") or val.startswith(" "):
                print("❌ Wrong: Spaces found around '=' sign!")
            else:
                print("✅ Correct: No spaces around '=' sign.")
                
            # Check quotes
            if (val.startswith('"') and val.endswith('"')) or (val.startswith("'") and val.endswith("'")):
                print("❌ Wrong: Quotes found around the API key!")
            else:
                print("✅ Correct: No quotes around the API key.")
else:
    print("❌ Cannot verify .env format (file missing).")

print("\n=== 4. HARDCODE TEST (temporary) ===")
# Extract key directly from .env to hardcode test it
if env_file.exists():
    env_content = env_file.read_text(encoding="utf-8")
    key_val = None
    for line in env_content.splitlines():
        if line.startswith("GROQ_API_KEY="):
            key_val = line.split("=", 1)[1].strip()
            # Strip quotes if they were mistakenly added
            if (key_val.startswith('"') and key_val.endswith('"')) or (key_val.startswith("'") and key_val.endswith("'")):
                key_val = key_val[1:-1]
            break
    
    if key_val:
        print(f"Hardcoding test with key value: {key_val[:8]}...")
        try:
            client = Groq(api_key=key_val)
            response = client.chat.completions.create(
                model="llama-3.1-8b-instant",
                messages=[{"role": "user", "content": "Say hello"}],
                max_tokens=20
            )
            print(f"Response: {response.choices[0].message.content.strip()}")
            print("✅ Groq API key is valid and working under hardcode test!")
        except Exception as e:
            err = str(e)
            if "401" in err or "unauthorized" in err.lower() or "invalid_api_key" in err.lower():
                print(f"❌ API key is invalid, check .env file. Server error: {err}")
            else:
                print(f"❌ Hardcoded test failed with error: {err}")
    else:
        print("❌ Could not extract key value for hardcode test.")
else:
    print("❌ Cannot perform hardcode test (.env missing).")
