"""Sylva Leaf backend v2.

Five voters answer in parallel, then a weighted agreement score is returned:
  crop    Kindwise Crop.health        (own key, daily cap)
  health  Kindwise plant health       (own key, daily cap)
  gem     Google Gemini
  grok    xAI Grok 4.7                (paid per token, daily cap)
  router  a ladder of free vision models (OpenRouter, optional Mistral and Groq)

The router tries the model that worked last, then the others in order. A model that fails is
benched for a time that DOUBLES after every repeated failure (1 min, 2, 4, ... up to 1 hour).
A scan never makes more than ROUTER_MAX_TRIES attempts, so failures cannot eat your free quota.

Keys are read ONLY from environment variables (.env locally, Render dashboard when deployed).
"""
import base64, hashlib, io, json, logging, os, re, threading, time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone

import requests
from dotenv import load_dotenv
from flask import Flask, jsonify, request
from flask_cors import CORS
from PIL import Image

load_dotenv()
log = logging.getLogger("sylva")
logging.basicConfig(level=logging.INFO)

# ---------- configuration (all from environment) ----------
def env_key(name):
    return os.getenv(name, "").strip().strip("\"'").strip()

def env_list(name, default):
    return [m.strip() for m in os.getenv(name, default).split(",") if m.strip()]

def env_int(name, default):
    try:
        return int(os.getenv(name, default))
    except ValueError:
        return int(default)

KW_CROP_KEY    = env_key("KINDWISE_CROP_KEY")
KW_HEALTH_KEY  = env_key("KINDWISE_HEALTH_KEY") or env_key("KINDWISE_KEY")   # old name still works
GEMINI_KEY     = env_key("GEMINI_KEY")
XAI_KEY        = env_key("XAI_API_KEY") or env_key("GROK_KEY")
OPENROUTER_KEY = env_key("OPENROUTER_KEY")
MISTRAL_KEY    = env_key("MISTRAL_KEY")
GROQ_KEY       = env_key("GROQ_KEY")

GEMINI_MODEL = os.getenv("GEMINI_MODEL", "gemini-3.5-flash")
GROK_MODEL   = os.getenv("GROK_MODEL", "grok-4.7")
GROK_BASE    = os.getenv("GROK_BASE_URL", "https://api.x.ai/v1")
KW_HEALTH_URLS = env_list("KINDWISE_HEALTH_URLS",
    "https://plant.id/api/v3/health_assessment,https://api.plant.id/v3/health_assessment")
KW_CROP_URL  = os.getenv("KINDWISE_CROP_URL", "https://crop.kindwise.com/api/v1/identification")

# free vision models, best first. Order = the order they are tried.
OPENROUTER_MODELS = env_list("OPENROUTER_MODELS",
    "google/gemma-4-31b-it:free,nvidia/nemotron-3.5-super-vl:free,google/gemma-4-26b-a4b-it:free,"
    "nvidia/nemotron-3-nano-omni-30b-a3b-reasoning:free,qwen/qwen3.8-27b:free,"
    "nvidia/nemotron-nano-12b-v2-vl:free,openrouter/free")
MISTRAL_MODELS = env_list("MISTRAL_MODELS", "mistral-small-latest")
GROQ_MODELS    = env_list("GROQ_MODELS", "meta-llama/llama-4-scout-17b-16e-instruct")
OPENROUTER_DISCOVER = os.getenv("OPENROUTER_DISCOVER", "1") == "1"   # also add new free image models found on OpenRouter

# max calls per UTC day for the voters that cost credits or have small free limits
CAPS = {"crop": env_int("CROP_DAILY_CAP", 10), "health": env_int("HEALTH_DAILY_CAP", 10),
        "grok": env_int("GROK_DAILY_CAP", 20), "openrouter": env_int("OPENROUTER_DAILY_CAP", 45)}
KINDWISE_MODE    = os.getenv("KINDWISE_MODE", "always")        # "always" or "when_uncertain"
TIMEOUT          = env_int("AI_TIMEOUT", 40)                   # seconds per AI call
GROK_TIMEOUT     = env_int("GROK_TIMEOUT", 90)                 # Grok reasons first, so it gets longer
ROUTER_MAX_TRIES = env_int("ROUTER_MAX_TRIES", 4)              # attempts per scan across the ladder
ROUTER_MAX_MODELS = env_int("ROUTER_MAX_MODELS", 15)
ORIGINS          = [o.strip() for o in os.getenv("ALLOWED_ORIGINS", "*").split(",") if o.strip()]

# voter id -> weight (ids must match the frontend)
WEIGHTS = {"crop": .25, "health": .20, "gem": .20, "grok": .20, "router": .15}

app = Flask(__name__)
app.config["MAX_CONTENT_LENGTH"] = 10 * 1024 * 1024
CORS(app, origins=ORIGINS)

PROMPT = (
    "You are a plant pathologist. Look at this photo of a plant, vegetable, tree or crop. "
    "Reply with ONLY a JSON object, no markdown, in exactly this shape: "
    '{"plant":"common name","disease":"most likely disease or pest, or Healthy","confidence":0.0,'
    '"severity":"Low|Moderate|High","cause":"one or two sentences",'
    '"organic":["up to 3 organic treatments"],"chemical":["up to 3 chemical treatments"],'
    '"prevention":["up to 3 prevention tips"]}. '
    "If you are unsure, still give your single best guess with a lower confidence."
)

# ---------- name normalization ----------
ALIASES = {
    "early blight": ["early blight", "alternaria"],
    "late blight": ["late blight", "phytophthora"],
    "powdery mildew": ["powdery mildew", "oidium"],
    "leaf mold": ["leaf mold", "leaf mould", "passalora", "cladosporium"],
    "septoria leaf spot": ["septoria"],
    "bacterial spot": ["bacterial spot", "xanthomonas"],
    "healthy": ["healthy", "no disease", "no visible disease"],
}
CROPS = r"^(tomato|potato|apple|corn|maize|grape|pepper|bell pepper|cherry|peach|strawberry|squash|soybean|orange|blueberry|raspberry)\s*"

def clean(s):
    return re.sub(r"\s+", " ", str(s or "").replace("___", " ").replace("_", " ")).strip()

def canon(name):
    t = re.sub(CROPS, "", clean(name).lower()).strip(" -:")
    for key, words in ALIASES.items():
        if any(w in t for w in words):
            return key
    return t

# ---------- image prep and reply parsing ----------
def prepare(raw):
    img = Image.open(io.BytesIO(raw)).convert("RGB")
    img.thumbnail((1024, 1024))
    buf = io.BytesIO()
    img.save(buf, "JPEG", quality=85)
    return buf.getvalue()

def parse_json(text):
    text = re.sub(r"```(?:json)?", "", text or "").strip()
    a, b = text.find("{"), text.rfind("}")
    if a < 0 or b <= a:
        raise ValueError("no JSON in model reply")
    return json.loads(text[a:b + 1])

def as_list(x):
    return [str(i) for i in x][:4] if isinstance(x, list) else ([str(x)] if x else [])

def llm_result(d):
    if not d.get("disease"):
        raise ValueError("reply had no disease field")
    return {"disease": clean(d["disease"]), "plant": clean(d.get("plant")) or None,
            "info": {"severity": str(d.get("severity") or "Unknown"), "cause": str(d.get("cause") or ""),
                     "organic": as_list(d.get("organic")), "chemical": as_list(d.get("chemical")),
                     "prevention": as_list(d.get("prevention"))}}

# ---------- daily caps ----------
_lock = threading.Lock()
_used = {}
def _today():
    return datetime.now(timezone.utc).date().isoformat()

def reserve(name):
    with _lock:
        u = _used.setdefault(name, {"day": _today(), "n": 0})
        if u["day"] != _today():
            u.update(day=_today(), n=0)
        if CAPS.get(name) and u["n"] >= CAPS[name]:
            return False
        u["n"] += 1
        return True

def refund(name):
    with _lock:
        if name in _used:
            _used[name]["n"] = max(0, _used[name]["n"] - 1)

def capped(name, fn):
    """Run fn under a daily cap; a failed call does not use up the cap."""
    if not reserve(name):
        raise RuntimeError(f"daily {name} cap reached")
    try:
        return fn()
    except Exception:
        refund(name)
        raise

# ---------- generic OpenAI-style chat call (OpenRouter, Mistral, Groq, xAI Grok) ----------
def chat_raw(base, key, model, prompt, jpeg=None, timeout=TIMEOUT, headers=None, extra=None):
    if jpeg:
        content = [{"type": "text", "text": prompt},
                   {"type": "image_url", "image_url": {"url": "data:image/jpeg;base64," + base64.b64encode(jpeg).decode()}}]
    else:
        content = prompt
    body = {"model": model, "messages": [{"role": "user", "content": content}]}
    body.update(extra or {})
    r = requests.post(base.rstrip("/") + "/chat/completions",
                      headers={"Authorization": f"Bearer {key}", **(headers or {})}, json=body, timeout=timeout)
    r.raise_for_status()
    msg = r.json()["choices"][0]["message"].get("content")
    if isinstance(msg, list):
        msg = "".join(p.get("text", "") for p in msg if isinstance(p, dict))
    if not msg or not msg.strip():
        raise ValueError("empty reply")
    return msg

def chat(*a, **k):
    return llm_result(parse_json(chat_raw(*a, **k)))

# ---------- voters: Kindwise x2, Gemini, Grok ----------
def call_crop_health(jpeg):
    r = requests.post(KW_CROP_URL, headers={"Api-Key": KW_CROP_KEY, "Content-Type": "application/json"},
                      json={"images": [base64.b64encode(jpeg).decode()]}, timeout=TIMEOUT)
    r.raise_for_status()
    res = r.json().get("result") or {}
    dis = (res.get("disease") or {}).get("suggestions") or []
    crop = (res.get("crop") or {}).get("suggestions") or []
    if not dis:
        raise ValueError("Crop.health returned no disease suggestions")
    return {"disease": clean(dis[0]["name"]), "plant": clean(crop[0]["name"]) if crop else None, "info": None}

def call_plant_health(jpeg):
    body = {"images": [base64.b64encode(jpeg).decode()]}
    headers = {"Api-Key": KW_HEALTH_KEY, "Content-Type": "application/json"}
    r = None
    for url in KW_HEALTH_URLS:                         # second address is tried only after a 404
        r = requests.post(url, params={"details": "description,treatment"}, headers=headers, json=body, timeout=TIMEOUT)
        if r.status_code != 404:
            break
    r.raise_for_status()
    res = r.json().get("result") or {}
    sugg = (res.get("disease") or {}).get("suggestions") or []
    healthy = res.get("is_healthy") or {}
    if healthy.get("binary") and (not sugg or (healthy.get("probability") or 0) >= .5):
        return {"disease": "Healthy", "plant": None, "info": None}
    if not sugg:
        raise ValueError("plant health returned no disease suggestions")
    top = max(sugg, key=lambda x: x.get("probability") or 0)
    det = top.get("details") or {}
    tr = det.get("treatment") if isinstance(det.get("treatment"), dict) else {}
    info = {"severity": "Unknown", "cause": str(det.get("description") or "")[:400],
            "organic": as_list(tr.get("biological")), "chemical": as_list(tr.get("chemical")),
            "prevention": as_list(tr.get("prevention"))}
    has = info["cause"] or info["organic"] or info["chemical"] or info["prevention"]
    return {"disease": clean(top["name"]), "plant": None, "info": info if has else None}

def call_gemini(jpeg, prompt=PROMPT, with_image=True):
    parts = [{"text": prompt}]
    if with_image:
        parts.append({"inline_data": {"mime_type": "image/jpeg", "data": base64.b64encode(jpeg).decode()}})
    r = requests.post(f"https://generativelanguage.googleapis.com/v1beta/models/{GEMINI_MODEL}:generateContent",
                      headers={"x-goog-api-key": GEMINI_KEY},
                      json={"contents": [{"parts": parts}],
                            "generationConfig": {"responseMimeType": "application/json", "temperature": 0.2}},
                      timeout=TIMEOUT)
    r.raise_for_status()
    ps = r.json()["candidates"][0]["content"]["parts"]
    return llm_result(parse_json("".join(p.get("text", "") for p in ps)))

def call_grok(jpeg, prompt=PROMPT):
    return chat(GROK_BASE, XAI_KEY, GROK_MODEL, prompt, jpeg, timeout=GROK_TIMEOUT)

# ---------- problem map: where on the photo, and which insects ----------
LOCATE_ON = os.getenv("LOCATE", "1") == "1"
LOCATE_PROMPT = (
    "You are an agricultural entomologist and plant pathologist. Look at this photo of a plant. "
    "Find every place where the plant shows a problem: disease symptoms, pest damage, nutrient trouble or insects. "
    "For EACH place give a tight bounding box. Reply with ONLY a JSON object, no markdown, in exactly this shape: "
    '{"findings":[{"label":"short name","kind":"insect|disease|damage|deficiency","severity":"Low|Moderate|High",'
    '"box_2d":[ymin,xmin,ymax,xmax],"note":"what you see, one sentence"}],'
    '"insects":[{"name":"common name (scientific name)","confidence":0.0,"what_it_does":"one sentence","control":"one or two practical tips"}],'
    '"summary":"one sentence saying where the problem is worst"}. '
    "box_2d values are integers from 0 to 1000, relative to the whole image (ymin, xmin, ymax, xmax). "
    "At most 6 findings. If the plant looks healthy, return an empty findings list. "
    "List an insect ONLY if you can actually see it. If no insect is visible, return an empty insects list."
)

def _box(b):
    try:
        ymin, xmin, ymax, xmax = [max(0.0, min(1000.0, float(v))) for v in list(b)[:4]]
    except Exception:
        return None
    if ymax - ymin < 8 or xmax - xmin < 8:
        return None
    return {"x": round(xmin / 1000, 4), "y": round(ymin / 1000, 4),
            "w": round((xmax - xmin) / 1000, 4), "h": round((ymax - ymin) / 1000, 4)}

def clean_map(d, source):
    kinds = {"insect", "disease", "damage", "deficiency"}
    sev = {"low": "Low", "moderate": "Moderate", "high": "High"}
    findings = []
    for f in (d.get("findings") or [])[:6]:
        if not isinstance(f, dict):
            continue
        box = _box(f.get("box_2d") or [])
        if not box:
            continue
        kind = str(f.get("kind") or "").lower()
        findings.append({"label": clean(f.get("label"))[:60] or "Problem area", "kind": kind if kind in kinds else "damage",
                         "severity": sev.get(str(f.get("severity") or "").lower(), "Moderate"),
                         "box": box, "note": str(f.get("note") or "")[:220]})
    insects = []
    for i in (d.get("insects") or [])[:4]:
        if not isinstance(i, dict) or not clean(i.get("name")):
            continue
        try:
            conf = max(0.0, min(1.0, float(i.get("confidence") or 0)))
        except (TypeError, ValueError):
            conf = 0.0
        insects.append({"name": clean(i.get("name"))[:80], "confidence": round(conf, 2),
                        "what_it_does": str(i.get("what_it_does") or "")[:220], "control": str(i.get("control") or "")[:220]})
    return {"findings": findings, "insects": insects, "summary": str(d.get("summary") or "")[:260], "source": source}

def call_locate(jpeg):
    """Gemini first (it returns reliable boxes); Grok as a fallback with approximate boxes."""
    last = None
    if GEMINI_KEY:
        try:
            r = requests.post(f"https://generativelanguage.googleapis.com/v1beta/models/{GEMINI_MODEL}:generateContent",
                              headers={"x-goog-api-key": GEMINI_KEY},
                              json={"contents": [{"parts": [{"text": LOCATE_PROMPT},
                                    {"inline_data": {"mime_type": "image/jpeg", "data": base64.b64encode(jpeg).decode()}}]}],
                                    "generationConfig": {"responseMimeType": "application/json", "temperature": 0.1}},
                              timeout=TIMEOUT)
            r.raise_for_status()
            ps = r.json()["candidates"][0]["content"]["parts"]
            return clean_map(parse_json("".join(p.get("text", "") for p in ps)), "gemini")
        except Exception as e:
            last = e
            log.info("map via gemini failed: %s", e)
    if XAI_KEY:
        try:
            txt = capped("grok", lambda: chat_raw(GROK_BASE, XAI_KEY, GROK_MODEL, LOCATE_PROMPT, jpeg, timeout=GROK_TIMEOUT))
            return clean_map(parse_json(txt), "grok")
        except Exception as e:
            last = e
            log.info("map via grok failed: %s", e)
    raise last or RuntimeError("no AI available for the problem map")

# ---------- the router: a ladder of free vision models ----------
PROVIDERS = {
    "openrouter": {"base": "https://openrouter.ai/api/v1", "headers": {"X-Title": "Sylva Leaf"}},
    "mistral":    {"base": "https://api.mistral.ai/v1", "headers": {}},
    "groq":       {"base": "https://api.groq.com/openai/v1", "headers": {}},
}
KEYS = {"openrouter": OPENROUTER_KEY, "mistral": MISTRAL_KEY, "groq": GROQ_KEY}
SKIP_WORDS = ("lyria", "safety", "guard", "embed", "rerank", "tts", "audio")   # listed as "vision" but cannot read plants

class Ladder:
    def __init__(self):
        self.lock = threading.Lock()
        self.fails = {}          # "provider:model" -> (consecutive failures, retry-after timestamp)
        self.blocked = {}        # provider -> timestamp (daily limit reached)
        self.good = None         # the model that answered last
        self.found, self.found_at = [], 0.0

    def discover(self):
        """Ask OpenRouter which free models accept images right now (public list, no key needed)."""
        if not OPENROUTER_DISCOVER or time.time() - self.found_at < 6 * 3600:
            return self.found
        self.found_at = time.time()
        try:
            r = requests.get(PROVIDERS["openrouter"]["base"] + "/models", timeout=10)
            r.raise_for_status()
            out = []
            for m in r.json().get("data", []):
                mid = m.get("id", "")
                mods = (m.get("architecture") or {}).get("input_modalities") or []
                if mid.endswith(":free") and "image" in mods and not any(w in mid for w in SKIP_WORDS):
                    out.append(mid)
            self.found = out
            log.info("openrouter discovery: %d free image models", len(out))
        except Exception as e:
            log.info("openrouter discovery skipped: %s", e)
        return self.found

    def candidates(self):
        c = []
        if OPENROUTER_KEY:
            c += [("openrouter", m) for m in OPENROUTER_MODELS]
        if MISTRAL_KEY:
            c += [("mistral", m) for m in MISTRAL_MODELS]
        if GROQ_KEY:
            c += [("groq", m) for m in GROQ_MODELS]
        if OPENROUTER_KEY:
            c += [("openrouter", m) for m in self.discover() if ("openrouter", m) not in c]
        return c[:ROUTER_MAX_MODELS]

    def ready(self):
        now = time.time()
        r = [(p, m) for p, m in self.candidates()
             if self.fails.get(f"{p}:{m}", (0, 0))[1] <= now and self.blocked.get(p, 0) <= now]
        r.sort(key=lambda pm: f"{pm[0]}:{pm[1]}" != self.good)      # last good model goes first, order otherwise kept
        return r

    def bench(self, key, base):
        with self.lock:
            n = self.fails.get(key, (0, 0))[0] + 1
            wait = min(3600, base * 2 ** (n - 1))                   # 1 min, 2, 4, 8 ... capped at 1 hour
            self.fails[key] = (n, time.time() + wait)
        return wait

    def attempt(self, p, m, jpeg):
        extra = {"max_tokens": 1500, "temperature": 0.2}
        if p == "openrouter" and not reserve("openrouter"):
            self.blocked["openrouter"] = time.time() + 600
            raise RuntimeError("OpenRouter daily cap reached")
        try:
            if p == "openrouter" and m.startswith("nvidia/"):       # Nemotron reasons by default and may return nothing
                try:
                    return chat(PROVIDERS[p]["base"], KEYS[p], m, PROMPT, jpeg, TIMEOUT, PROVIDERS[p]["headers"],
                                {**extra, "reasoning": {"enabled": False}})
                except requests.HTTPError as e:
                    if e.response.status_code != 400:
                        raise
            return chat(PROVIDERS[p]["base"], KEYS[p], m, PROMPT, jpeg, TIMEOUT, PROVIDERS[p]["headers"], extra)
        except requests.HTTPError as e:
            code, body = e.response.status_code, (e.response.text or "")[:300].lower()
            if code == 429 and ("per-day" in body or "daily" in body or "per day" in body):
                self.blocked[p] = time.time() + 3600                # daily limit: stop asking this provider for an hour
            raise

    def run(self, jpeg):
        tries, last = 0, None
        for p, m in self.ready():
            if tries >= ROUTER_MAX_TRIES:
                break
            if self.blocked.get(p, 0) > time.time():        # provider hit its daily limit during this scan
                continue
            tries += 1
            key = f"{p}:{m}"
            try:
                res = self.attempt(p, m, jpeg)
                with self.lock:
                    self.fails.pop(key, None)
                    self.good = key
                res["model"] = key
                return res
            except requests.HTTPError as e:
                code = e.response.status_code
                wait = self.bench(key, 1800 if code in (400, 404) else 60)   # a removed model stays benched longer
                log.info("router %s failed: HTTP %s, benched %ds", key, code, wait)
                last = e
            except Exception as e:
                wait = self.bench(key, 60)
                log.info("router %s failed: %s, benched %ds", key, e, wait)
                last = e
        raise last or RuntimeError("no free vision model is ready right now (all benched)")

    def status(self):
        now = time.time()
        rows = []
        for p, m in self.candidates():
            k = f"{p}:{m}"
            left = max(self.fails.get(k, (0, 0))[1], self.blocked.get(p, 0)) - now
            rows.append({"model": k, "status": "ready" if left <= 0 else f"benched {int(left)}s"})
        return {"last_good": self.good, "models": rows}

ladder = Ladder()
if OPENROUTER_KEY and OPENROUTER_DISCOVER:
    threading.Thread(target=ladder.discover, daemon=True).start()

# ---------- running the voters ----------
def free_jobs(jpeg):
    j = {}
    if GEMINI_KEY:
        j["gem"] = lambda: call_gemini(jpeg)
    if XAI_KEY:
        j["grok"] = lambda: capped("grok", lambda: call_grok(jpeg))
    if OPENROUTER_KEY or MISTRAL_KEY or GROQ_KEY:
        j["router"] = lambda: ladder.run(jpeg)
    if LOCATE_ON and (GEMINI_KEY or XAI_KEY):
        j["_map"] = lambda: call_locate(jpeg)           # not a voter: it draws the problem map
    return j

def kindwise_jobs(jpeg):
    j = {}
    if KW_CROP_KEY:
        j["crop"] = lambda: capped("crop", lambda: call_crop_health(jpeg))
    if KW_HEALTH_KEY:
        j["health"] = lambda: capped("health", lambda: call_plant_health(jpeg))
    return j

def run(jobs):
    out = {}
    if not jobs:
        return out
    with ThreadPoolExecutor(max_workers=len(jobs)) as ex:
        futs = {ex.submit(fn): k for k, fn in jobs.items()}
        for f in as_completed(futs):
            k = futs[f]
            try:
                out[k] = f.result()
            except requests.HTTPError as e:
                log.warning("%s failed: HTTP %s", k, e.response.status_code)   # 401 key, 429 limit, 404 model or url
                out[k] = None
            except Exception as e:
                log.warning("%s failed: %s", k, e)
                out[k] = None
    return out

# ---------- voting ----------
def tally(results):
    valid = {k: v for k, v in results.items() if v}
    total = sum(WEIGHTS[k] for k in valid)
    sums = {}
    for k, v in valid.items():
        c = canon(v["disease"])
        sums[c] = sums.get(c, 0) + WEIGHTS[k]
    if not sums:
        return None, 0.0, 0, 0
    top = max(sums, key=sums.get)
    agree = sum(1 for v in valid.values() if canon(v["disease"]) == top)
    return top, sums[top] / total, agree, len(valid)

def explain(plant, disease):
    """Treatment text when only the specialist models (no LLM) backed the winning disease."""
    prompt = (f"Plant: {plant or 'unknown'}. Disease: {disease}. Reply ONLY with the JSON shape described "
              f"here, no image is provided: {PROMPT}")
    attempts = []
    if GEMINI_KEY:
        attempts.append(lambda: call_gemini(None, prompt, with_image=False))
    if XAI_KEY:
        attempts.append(lambda: capped("grok", lambda: call_grok(None, prompt)))
    for fn in attempts:
        try:
            return fn()["info"]
        except Exception as e:
            log.warning("explain failed: %s", e)
    return {"severity": "Unknown", "cause": "Treatment details were not available for this result.",
            "organic": [], "chemical": [], "prevention": []}

# ---------- cache ----------
_cache, CACHE_MAX, CACHE_TTL = {}, 200, 24 * 3600
def cache_get(k):
    hit = _cache.get(k)
    return hit[1] if hit and time.time() - hit[0] < CACHE_TTL else None
def cache_put(k, v):
    if len(_cache) >= CACHE_MAX:
        _cache.pop(min(_cache, key=lambda x: _cache[x][0]))
    _cache[k] = (time.time(), v)

# ---------- routes ----------
@app.get("/")
def index():
    return jsonify(status="ok", service="sylva-leaf")

@app.get("/health")
def health():
    return jsonify(voters={"crop": bool(KW_CROP_KEY), "health": bool(KW_HEALTH_KEY), "gem": bool(GEMINI_KEY),
                           "grok": bool(XAI_KEY), "router": bool(OPENROUTER_KEY or MISTRAL_KEY or GROQ_KEY)},
                   usage_today={k: v["n"] for k, v in _used.items()}, daily_caps=CAPS, router=ladder.status())

@app.post("/scan")
def scan():
    f = request.files.get("image")
    if not f:
        return jsonify(error="No photo received. Choose a photo and try again."), 400
    try:
        jpeg = prepare(f.read())
    except Exception:
        return jsonify(error="That file is not a readable photo. Use a JPG, PNG or WebP image."), 400

    key = hashlib.sha256(jpeg).hexdigest()
    cached = cache_get(key)
    if cached:
        return jsonify({**cached, "cached": True})

    free, kw = free_jobs(jpeg), kindwise_jobs(jpeg)
    if KINDWISE_MODE == "always":
        results = run({**free, **kw})
        mp = results.pop("_map", None)
    else:
        results = run(free)
        mp = results.pop("_map", None)
        if kw:
            _, score, _, valid = tally(results)
            if score < .8 or valid < 2:                    # only spend Kindwise credits when the free AIs disagree
                results.update(run(kw))

    top, score, agree, valid = tally(results)
    if not top:
        return jsonify(error="No AI model could read this photo right now. Please try again in a minute."), 502

    votes = {k: (results[k]["disease"] if results.get(k) else None) for k in WEIGHTS}
    backers = [results[k] for k in WEIGHTS if results.get(k) and canon(results[k]["disease"]) == top]
    plant = next((b["plant"] for b in backers if b.get("plant")), None)
    info = next((b["info"] for b in backers if b.get("info")), None)
    display = top.title()
    if score >= .5 and not info:
        info = explain(plant, display)
    info = {**(info or {"severity": "Unknown", "cause": "", "organic": [], "chemical": [], "prevention": []}),
            "plant": plant or "Unknown plant", "disease": display}

    body = {"plant": info["plant"], "disease": display, "score": round(score, 3), "agree": agree,
            "valid": valid, "uncertain": score < .5, "votes": votes, "info": info, "cached": False,
            "models": {k: v["model"] for k, v in results.items() if v and v.get("model")}, "map": mp}
    cache_put(key, body)
    return jsonify(body)

if __name__ == "__main__":
    app.run(host="0.0.0.0", port=int(os.getenv("PORT", 5000)), debug=os.getenv("FLASK_DEBUG") == "1")
