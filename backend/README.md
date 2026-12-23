# Sylva Leaf backend

## Where the API keys go
Local: copy `.env.example` to `.env` and paste each key after its name (no quotes, no spaces).
Deployed: add the same names in Render, under your service's Environment tab.

| Name | Where to get it |
| --- | --- |
| KINDWISE_KEY | admin.kindwise.com (Crop.health) |
| GEMINI_KEY | aistudio.google.com |
| HF_TOKEN | huggingface.co/settings/tokens (Read token) |
| OPENROUTER_KEY | openrouter.ai, Keys (powers Gemma and Nemotron) |

## Run it on your computer
    python -m venv venv
    venv\Scripts\activate        (Windows)   |   source venv/bin/activate   (Mac/Linux)
    pip install -r requirements.txt
    python check_keys.py plant.jpg     (tests each AI one by one)
    python app.py                      (runs at http://localhost:5000)

In `index.html`, set `const API_URL = "http://localhost:5000";` and open the page.

## Deploy on Render
1. Put this folder in a GitHub repo (`.env` is ignored by `.gitignore`).
2. Render: New, Web Service, pick the repo.
3. Build command: `pip install -r requirements.txt`
4. Start command: `gunicorn app:app --workers 1 --threads 8 --timeout 90`
   (keep 1 worker so the cache and the Crop.health daily cap are shared)
5. Add the four keys and `ALLOWED_ORIGINS=https://your-site.netlify.app` under Environment.
6. In `index.html` set `const API_URL = "https://your-service.onrender.com";` (no slash at the end), then redeploy the frontend.

Render's free plan sleeps when idle, so open `https://your-service.onrender.com/health` a minute before a demo.

## What `/scan` does
Receives `image`, shrinks it, returns a cached answer if the same photo was scanned before, otherwise asks all available AIs in parallel (a failed AI is skipped), merges names like "Alternaria" and "Early Blight", and returns `votes`, `score`, and `info` (cause, severity, treatments, prevention). Crop.health calls stop at `CROP_DAILY_CAP` per day.
