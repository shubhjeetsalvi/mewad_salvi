# Free deploy: GitHub + Neon + Render

1. neon.com पर account → New Project (region: Singapore) → Connect → connection string copy करें।
2. github.com → New repository (Private) → "uploading an existing file" → zip खोलकर सारी files और static folder डालें।
3. render.com → New → Web Service → repo चुनें → Region: Singapore → Instance: Free
   Build Command: pip install -r requirements.txt
   Start Command: uvicorn main:app --host 0.0.0.0 --port $PORT --proxy-headers --forwarded-allow-ips='*'
4. Environment Variables:
   DATABASE_URL = Neon वाली string
   ADMIN_PASSWORD = कोई लंबा password
5. Deploy. फिर एक test form भरें और https://APP-NAME.onrender.com/admin खोलें (username कुछ भी)।

## अपने कंप्यूटर पर
pip install -r requirements.txt
ADMIN_PASSWORD set करके: uvicorn main:app --reload  →  http://127.0.0.1:8000
