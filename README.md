# Madrigal

A local, multi-provider AI coding studio with:

- **Simultaneous Multi-Provider APIs**: OpenRouter, Gemini, OpenAI, Groq, DeepSeek, Together AI, Ollama, Colab / llama-server, and any OpenAI-compatible endpoint.
- **Dynamic Context & Output Budgets**: Automatically adapts context window and max output tokens per model and task.
- **Project Folders & Local Permissions**: Agent mode groups chats under project folders with a workspace picker and runtime-enforced `Request Review` / `Auto` / `Turbo` shell permissions.
- **Live `/model` & `/skill` Menus**: Switch providers/models or browse skills right from the composer bar.
- **Antigravity-style Settings**: Providers accordion, Models, Custom Agent Presets (`Web Beast` included), real cross-session Usage telemetry, Plugins (29 MCP presets), Automations (background scheduler), and live themes.
- **Chat | Trajectory | Statistics**: Built-in step-by-step execution trace and session stats dashboard.
- **Local Voice Transcription**: Offline `faster-whisper` mic-to-text.

## Quick Start

```bash
python app.py
```

Open `http://127.0.0.1:8765` (or set `MADRIGAL_PORT=8766`).

### Optional environment variables
- `MADRIGAL_HOST` — bind address (default `127.0.0.1`; set `0.0.0.0` for LAN access)
- `MADRIGAL_PORT` — server port (default `8765`)
- `MADRIGAL_AUTH_TOKEN` — required token when exposing beyond localhost
- `MADRIGAL_SKILLS_DIR` — optional extra skills directory

## Security Note

API keys, chat sessions, uploads, and browser profiles are stored locally in `config.json` and `data/` and are excluded by `.gitignore`.
