# CallSiam — Thai Voice Call Center Bot

Real-time Thai call center voice bot prototype: microphone capture → RMS Voice Activity Detection (VAD) → Deepgram STT → OpenRouter LLM streaming → Edge TTS playback.

**Python**: 3.10+ | **Scope**: Single local mic/speaker session

---

## Quick Start

```bash
# 1. Install dependencies
pip install -r requirements.txt

# 2. Configure API keys via .env (recommended) or config.development.json
cp .env.example .env
# Edit .env and set DEEPGRAM_API_KEY, OPENROUTER_API_KEY, EDGE_TTS_KEY
# (Optional) cp config.development.json.example config.development.json

# 3. Start an OpenAI-compatible Edge TTS server on port 5050
#    serving POST http://localhost:5050/v1/audio/speech (e.g. openai-edge-tts)

# 4. Run the bot
python main.py
```

Speak into your microphone and the bot will respond through your speakers. Press `Ctrl+C` to stop.

---

## Features

- **Real-time Voice Loop**: Mic capture → VAD → Deepgram STT → OpenRouter streaming → TTS → FFmpeg PCM playback
- **Self-talk Prevention**: Mutes mic capture during STT/LLM/TTS playback and drains stale audio before listening again
- **Bounded VAD & History**: Caps continuous noise segments (`max_speech_frames`) and conversation history length
- **Thai-safe Sentence Splitting**: Avoids mid-word/combining-mark cuts when streaming LLM output to TTS
- **In-memory LRU TTS Cache & HTTP Pooling**: Reuses connections and caches repeated TTS phrases

---

## Architecture

```text
app/
├── configuration.py        # Config dataclasses, env/file loading & key validation
├── constants.py            # Shared technical constants (audio channels/dtype, patterns, SSE)
├── controllers/
│   └── voice_bot.py        # Main loop, Thai sentence splitter, turn management
└── services/
    ├── _core.py            # Shared requests.Session pool
    ├── audio_io.py         # Microphone input (mute/bounded queue) & FFmpeg speaker output
    ├── vad.py              # RMS energy VAD with silence & max-speech cutoff
    ├── stt.py              # Deepgram Speech-to-Text
    ├── llm.py              # OpenRouter SSE streaming client
    └── tts.py              # OpenAI-compatible Edge TTS client with LRU cache
tests/
└── test_voice_bot.py       # Unit tests (no mic/API required)
```

---

## Configuration

### 1. API Keys

Environment variables (`.env` or shell) take precedence over `config.<SITE>.json`. Placeholder values (`YOUR_*` / `your-*`) are rejected at startup.

```bash
export DEEPGRAM_API_KEY=your_real_key
export OPENROUTER_API_KEY=your_real_key
export EDGE_TTS_KEY=your_real_key
```

> **Note:** `config.*.json` is gitignored — keep real keys out of git and edit only your local copy of `config.development.json.example`.

### 2. Key Settings (`config.development.json.example`)

- **`audio`**: `sample_rate` (`16000`), `frame_ms` (`20`), `min_audio_bytes` (`6000`), `output_sample_rate` (`24000`), `output_blocksize` (`1024`)
- **`vad`**: `padding_frames` (`4`), `max_silence_frames` (`10`), `rms_threshold` (`180`), `max_speech_frames` (`750`, ~15s cap)
- **`tts`**: `url` (`http://localhost:5050/v1/audio/speech`), `voice` (`th-TH-PremwadeeNeural`), `speed` (`1.18`)
- **`llm`**: `model` (`openai/gpt-4o-mini`), `temperature` (`0.5`), `max_tokens` (`80`)
- **`text_processing`**: `min_text_length` (`2`), `sentence_pattern`, `max_buffer_length` (`100`)

---

## Requirements

- **Python** 3.10+
- **FFmpeg** on system `PATH` (for MP3 → PCM decoding):
  - Linux: `sudo apt install ffmpeg`
  - macOS: `brew install ffmpeg`
  - Windows: https://ffmpeg.org/download.html
- **API keys**: Deepgram (STT), OpenRouter (LLM), and an OpenAI-compatible Edge TTS server at `http://localhost:5050/v1/audio/speech` (e.g. `openai-edge-tts`)

---

## Running Tests

```bash
python3 -m unittest discover -s tests -v
```

---

## Troubleshooting

| Issue | Solution |
|-------|----------|
| `Missing or placeholder DEEPGRAM_API_KEY` | Set real keys in `.env` or your local `config.development.json` |
| `ModuleNotFoundError` | Run `pip install -r requirements.txt` |
| `TTS generation failed` / connection refused on `5050` | Start your local OpenAI-compatible Edge TTS server on port `5050` |
| `No speech detected` | **Decrease** `vad.rms_threshold` (lower = more sensitive to quiet speech) |
| Background noise triggers bot constantly | **Increase** `vad.rms_threshold` (higher = less sensitive to noise) |
| Speech cut off mid-sentence | Increase `vad.max_silence_frames` |

See [QUICK_START.md](QUICK_START.md) for a step-by-step setup guide.
