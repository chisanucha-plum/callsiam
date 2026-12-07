# Quick Start Guide

Get the CallSiam voice bot running locally in a few minutes.

## Prerequisites

- Python 3.10+
- FFmpeg installed and available on `PATH` (`ffmpeg -version`)
- Deepgram API key & OpenRouter API key
- A local OpenAI-compatible Edge TTS server (such as `openai-edge-tts`) listening at `http://localhost:5050/v1/audio/speech`

## Step-by-Step Setup

### 1. Install Dependencies

```bash
pip install -r requirements.txt
```

### 2. Configure API Keys

**Option A: `.env` file (Recommended)**

```bash
cp .env.example .env
```

Edit `.env` with your real keys:

```env
DEEPGRAM_API_KEY=your_real_deepgram_key
OPENROUTER_API_KEY=your_real_openrouter_key
EDGE_TTS_KEY=your_real_edge_tts_key
```

**Option B: Local config file**

```bash
cp config.development.json.example config.development.json
```

Edit `config.development.json` (`config.*.json` is gitignored). Non-empty environment variables always override values in the config file.

### 3. Verify FFmpeg

```bash
ffmpeg -version
```

- **Linux**: `sudo apt install ffmpeg`
- **macOS**: `brew install ffmpeg`
- **Windows**: https://ffmpeg.org/download.html

### 4. Start Edge TTS Server

Start your OpenAI-compatible Edge TTS server so `POST http://localhost:5050/v1/audio/speech` accepts JSON payloads (`input`, `voice`, `response_format`, `speed`) and returns MP3 bytes.

### 5. Run the Bot

```bash
python main.py
```

Speak into your microphone in Thai and press `Ctrl+C` to stop.

### 6. Run Unit Tests

```bash
python3 -m unittest discover -s tests -v
```

## Tuning Tips

- **Bot doesn't pick up quiet speech**: **Decrease** `vad.rms_threshold` (e.g. `120`).
- **Noisy room triggers false speech**: **Increase** `vad.rms_threshold` (e.g. `250`).
- **Bot cuts you off mid-sentence**: Increase `vad.max_silence_frames` (e.g. `15`).
- **Longer monologues**: Adjust `vad.max_speech_frames` (default `750` ≈ 15 seconds at 20ms/frame).

## Environment Variables

| Variable | Required | Description |
|----------|----------|-------------|
| `DEEPGRAM_API_KEY` | Yes | Deepgram API key for STT |
| `OPENROUTER_API_KEY` | Yes | OpenRouter API key for LLM |
| `EDGE_TTS_KEY` | Yes | Bearer key for Edge TTS server |
| `SITE` | No | Config file environment (`config.<SITE>.json`, default `development`) |

See [README.md](README.md) for architecture and troubleshooting details.
