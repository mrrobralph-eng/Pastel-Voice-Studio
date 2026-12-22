# Pastel Voice Studio

A responsive narrative speech studio powered by Python, FastAPI, **Kokoro-82M (`kokoro-onnx`)** neural voices (with automatic CMU Flite offline fallback), and PyAV (`libmp3lame`). Features SSML parsing, novel-length chunk streaming (reliable JSON polling + SSE), 10 diverse US & British built-in voices, editable cast characters, consent-verified voice cloning (using weighted Kokoro voice-style blends), and MP3/WAV downloads.

---

## Local Development (with Natural Kokoro-82M Voices)

### Prerequisites
- Python 3.12+ (3.10–3.13 supported by `kokoro-onnx`)
- System packages:
  - Debian/Ubuntu: `sudo apt-get install -y espeak-ng libespeak-ng1 libflite1`
  - macOS: `brew install espeak-ng`
- Python packages from `requirements.txt` (PyAV >= 12 binary wheels bundle FFmpeg and `libmp3lame`)

### Setup & Run
```bash
pip install -r requirements.txt
python3 scripts/download_kokoro.py   # downloads kokoro-v1.0.onnx (~310 MB) + voices-v1.0.bin (~28 MB)
python3 -m uvicorn main:app --host 127.0.0.1 --port 8000
```
Open `http://127.0.0.1:8000`. The top-right status pill will read **`Ready · Kokoro`** when the neural model is active (or **`Ready · Offline`** when falling back to CMU Flite).

---

## Run with Docker (Kokoro-82M Pre-Baked)

The `Dockerfile` installs `espeak-ng`, `kokoro-onnx`, and downloads the Kokoro-82M v1.0 model weights into `/app/models` at image build time:

```bash
docker build -t pastel-voice-studio .
docker run --rm -p 8080:8080 -v pastel_voice_data:/app/data pastel-voice-studio
```
Open `http://localhost:8080`.

---

## Deploy to Google Cloud Run (Public URL)

> **Important:** Because this app uses a custom `Dockerfile` (for `espeak-ng`, `libflite1`, and baked Kokoro-82M weights), Cloud Run builds require a **standard billed Google Cloud project (`BYOP`)** (billing-free Starter Tier sandboxes do not allow server-side `Dockerfile` builds).

1. Set your project and region:
   ```bash
   PROJECT_ID="your-gcp-project-id"
   REGION="us-east1"   # e.g. europe-west2 (London) or us-central1
   ```
2. Deploy from this directory (`--memory=2Gi` gives Kokoro-82M plenty of headroom on CPU):
   ```bash
   CLOUDSDK_CORE_INTERACTIVE_UX_STYLE=OFF gcloud alpha run deploy pastel-voice-studio \
     --project="${PROJECT_ID}" \
     --source . \
     --run-upload \
     --region="${REGION}" \
     --allow-unauthenticated \
     --memory=2Gi \
     --cpu=2 \
     --timeout=300 \
     --session-affinity \
     --labels=managed-by=antigravity \
     --quiet
   ```
   - `--session-affinity` routes follow-up polling/SSE stream, chunk, and MP3/WAV download requests to the same container instance holding the in-memory job.
   - `--timeout=300` prevents long novel-length synthesis jobs from timing out.
3. *(Optional)* Map a free `<subdomain>.cloud.run` custom domain (takes **8–10 seconds** to propagate):
   ```bash
   gcloud alpha run domain-mappings create \
     --service=pastel-voice-studio \
     --domain=my-pastel-studio.cloud.run \
     --project="${PROJECT_ID}" \
     --region="${REGION}" \
     --quiet
   ```

---

## Deploy to Render (Public URL)

1. Push this `pastel-voice-studio` folder to a GitHub repository (`.gitignore` excludes `data/` and large `models/*.onnx` / `models/*.bin` weights).
2. In [Render](https://render.com), click **New → Blueprint** and connect the repository.
3. Render reads `render.yaml`, builds the `Dockerfile` (with Kokoro-82M baked in), checks `/api/health`, and gives you a public `https://<service-name>.onrender.com` URL.
4. *(Note on RAM)* `render.yaml` defaults to `plan: standard` (2 GB RAM) for smooth Kokoro-82M synthesis. If you prefer Render's 512 MB free tier, change `plan: free` and set `TTS_BACKEND=flite`.

---

## Built-in Voice Mapping (Kokoro-82M v1.0)

| Studio Voice | Kokoro Voice | Accent | Style |
| --- | --- | --- | --- |
| Clara | `af_heart` | US English | Warm alto narrator |
| Aria | `af_bella` | US English | Bright youthful soprano |
| Evelyn | `af_nicole` | US English | Velvet contralto |
| Marcus | `am_michael` | US English | Grounded baritone |
| Callum | `bm_lewis` | British English | Warm tenor storyteller |
| Fiona | `bf_emma` | British English | Lyrical mezzo |
| Leo | `am_adam` | US English | Crisp modern tenor |
| Arthur | `bm_george` | British English | Deep elder baritone |
| Maya | `bf_isabella` | British English | Soft intimate voice |
| Jules | `af_sky` | US English | Nimble whimsical mid |

**Custom Cloned Voices:** When you clone a voice with a verified consent recording, the analyzer extracts the speaker's fundamental pitch (`F0`), brightness, cadence, and accent hint to build a **weighted 2-voice Kokoro neural embedding blend** (`kokoro_blend`). *(For literal acoustic zero-shot voice cloning of a specific human voice, pair the studio with a GPU model like Chatterbox/XTTS-v2 or a cloud cloning API such as ElevenLabs/Cartesia.)*

---

## Environment Variables

| Variable | Default | Purpose |
| --- | --- | --- |
| `TTS_BACKEND` | `auto` | `auto` (Kokoro if installed, else Flite), `kokoro` (require Kokoro), or `flite` |
| `MODELS_DIR` | `./models` (`/app/models` in Docker) | Directory holding `kokoro-v1.0.onnx` and `voices-v1.0.bin` |
| `KOKORO_AUTO_DOWNLOAD` | `false` | If `true`, auto-downloads Kokoro weights on first run when missing |
| `DATA_DIR` | `./data` (`/app/data` in Docker) | Directory for cloned voices, consent records, and characters |
| `PORT` | `8080` | Listening HTTP port |
| `HOST` | `0.0.0.0` (cloud) / `127.0.0.1` (local) | Bind address |
