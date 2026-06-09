import requests, time
r = requests.post('http://127.0.0.1:8000/scan')
print('post', r.status_code, r.text)
if r.status_code!=200:
    raise SystemExit()
job = r.json()['job_id']
print('job', job)
for _ in range(240):
    s = requests.get(f'http://127.0.0.1:8000/scan/{job}')
    data = s.json()
    print(data['status'], data.get('current_page'), data.get('error'))
    if data['status']!='running' and data['status']!='pending':
        print('final', data['status'])
        print(data.get('error'))
        print('report:', data.get('report') is not None)
        break
    time.sleep(1)
