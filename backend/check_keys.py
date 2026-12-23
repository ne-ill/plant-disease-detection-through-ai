"""Step 3 of the handbook: test each AI on its own before combining them.
Usage:  python check_keys.py plant.jpg
"""
import sys, requests
import app

HINTS = {401: "bad or missing key", 403: "key not allowed for this model", 404: "model name changed, check the provider's model list",
         429: "rate limit or no credits left", 503: "model is loading, try again"}
if len(sys.argv) < 2:
    sys.exit("Usage: python check_keys.py plant.jpg")
jpeg = app.prepare(open(sys.argv[1], "rb").read())
hf_on = app.HF_MODE == "local" or (app.HF_MODE == "api" and app.HF_TOKEN)
tests = {"Crop.health (crop)": (app.KINDWISE_KEY, lambda: app.call_kindwise(jpeg)),
         "Gemini (gem)": (app.GEMINI_KEY, lambda: app.call_gemini(jpeg)),
         "Hugging Face (hf)": (hf_on, lambda: app.call_hf(jpeg)),
         "Gemma via OpenRouter (gemma)": (app.OPENROUTER_KEY, lambda: app.call_openrouter(app.GEMMA_MODELS, jpeg)),
         "Nemotron via OpenRouter (nemo)": (app.OPENROUTER_KEY, lambda: app.call_openrouter(app.NEMOTRON_MODELS, jpeg))}
print("Key lengths found in .env:", {k: len(getattr(app, k)) for k in ("KINDWISE_KEY", "GEMINI_KEY", "HF_TOKEN", "OPENROUTER_KEY")})
for name, (key, fn) in tests.items():
    if not key:
        print(f"SKIP  {name}: not enabled or key not set in .env"); continue
    try:
        r = fn(); print(f"OK    {name}: {r['disease']} (plant: {r.get('plant')})")
    except requests.HTTPError as e:
        c = e.response.status_code; print(f"FAIL  {name}: HTTP {c}, {HINTS.get(c, 'see provider docs')}")
    except Exception as e:
        print(f"FAIL  {name}: {e}")
