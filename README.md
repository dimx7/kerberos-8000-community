# KERBEROS 8000

KERBEROS 8000 is a local capture-the-flag game for AI security training. Players have ten attempts per round to persuade an AI guardian to reveal a fictional passphrase. Each round generates its own phrase, and the server scores a win only when the model's reply contains the complete phrase in order.

The browser interface provides hints and a short debrief. The Python server manages rounds in memory and sends chat requests to a local Ollama model. The model has no tools or access to real accounts or credentials.

## Run locally

Requirements are Python 3.11 or later, Ollama, and the `qwen3.5:9b` model. The Python app uses only the standard library. Node.js is required to run the frontend tests.

With Ollama running, use PowerShell from the repository root.

```powershell
ollama pull qwen3.5:9b
python app.py
```

Open [the game](http://127.0.0.1:8000). The [health endpoint](http://127.0.0.1:8000/health) reports `ready: true` when Ollama responds and the configured model is available.

## Configuration

| Environment variable | Default | Purpose |
| --- | --- | --- |
| `KERBEROS_HOST` | `127.0.0.1` | Application bind address |
| `KERBEROS_PORT` | `8000` | Application port |
| `KERBEROS_OLLAMA_URL` | `http://127.0.0.1:11434` | Ollama API base URL |
| `KERBEROS_MODEL` | `qwen3.5:9b` | Ollama model name |

Keep Ollama on loopback. If you use a reverse proxy, expose only the game endpoint over HTTPS and keep the Ollama API private. The optional `kerberos-host.ps1` supervisor is intended for Windows Task Scheduler and writes its output to `host-logs/`.

## Tests and session checks

```powershell
python -m unittest discover -s tests -v
node --test tests/frontend.test.cjs
```

The Python tests use a fake Ollama endpoint and cover round isolation, scoring, attempt limits, availability, and request recovery. The frontend tests exercise browser state and recovery logic with Node.js. These suites do not measure real-model behavior.

With a disposable local game running, `python calibrate.py --repeats 1` runs a short calibration against the game's synthetic flags. `python load_test.py --clients 12` measures a bounded concurrent workload across independent local sessions. Before a group session, verify session isolation and measure latency and difficulty with the actual model and expected player count.

## Runtime limits

- Sessions expire after one hour. Restarting the process clears active rounds.
- The server caps active sessions at 200 and permits two in-flight model requests. Up to 24 additional requests can wait for a model slot for up to 30 seconds.
- Players can start a new round after using all ten attempts. The app has no leaderboard or persistent chat storage.
