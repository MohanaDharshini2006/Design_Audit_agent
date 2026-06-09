from selenium import webdriver
from selenium.webdriver.chrome.service import Service
from webdriver_manager.chrome import ChromeDriverManager
from selenium.webdriver.chrome.options import Options
import time

URL = 'http://127.0.0.1:8000/level1.html'

opts = Options()
opts.add_argument('--headless=new')
opts.add_argument('--no-sandbox')
opts.add_argument('--disable-dev-shm-usage')
opts.add_argument('--disable-gpu')
opts.set_capability('goog:loggingPrefs', {'browser': 'ALL'})

service = Service(ChromeDriverManager().install())

driver = webdriver.Chrome(service=service, options=opts)
try:
    driver.get(URL)
    time.sleep(3)
    logs = driver.get_log('browser')
    found = False
    for entry in logs:
        msg = entry.get('message','')
        if 'showError called:' in msg:
            print('FOUND showError log:', msg)
            found = True
    if found:
        print('AUTO-ERROR: showError was called on page load')
        exit(2)
    else:
        print('OK: No showError logs detected on load')
        exit(0)
finally:
    driver.quit()
