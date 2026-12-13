<p align="center">
  <img src="static/icon.png" alt="type-racer" width="128" height="128" />
</p>

<h1 align="center">type-racer</h1>

<p align="center">
  A self-hosted typing race game: practice against the clock, or race friends and bots on the same passage.
</p>

---

## Features

- **Practice**: race the clock on a passage, with live speed and accuracy, a result card, and your personal best per language.
- **Race rooms**: open a room, share its link or code, add bots, and start when everyone is in. Every racer is a keycap sliding toward a checkered finish line.
- **History**: every finished race, with your progress in each language.
- **19 spoken languages**, including right-to-left Arabic and character-per-minute scoring for Japanese, Chinese and Korean.
- **17 programming languages** (Python, JavaScript, TypeScript, Go, Rust, C, C++, C#, Java, Kotlin, Swift, Ruby, PHP, SQL, Bash, HTML, CSS). Enter types the newline, Tab types the indentation, and you can skip leading indentation.
- **Short, medium or long** passages.
- A mistake has to be fixed before you can go on. Esc restarts.

It also comes with accounts and admin tools: link-based sign-in (no open signup), optional passwords and two-factor sign-in, invite links, API keys, an MCP server, webhooks, file uploads, themes, keyboard shortcuts, logs, metrics and backups.

## Quick start

Requires Python 3 on your PATH (Docker uses Python 3.14).

```bash
scripts/run.sh
```

This creates `.venv`, installs `app/requirements.txt` and starts the server on port 37777. On the very first start it prints the owner's login link. To get a fresh one at any time:

```bash
scripts/login.sh
```

Stop the server with Ctrl-C, or from another terminal:

```bash
scripts/run.sh stop
```

Windows: use `scripts\run.bat` and `scripts\login.bat`.

## Running with Docker

For anything long-lived or internet-facing, run the hardened container (read-only filesystem, dropped capabilities, pid and memory limits):

```bash
docker/run.sh
```

`scripts/login.sh` finds the running container and prints a login link for it. The `docker/` folder also has `logs.sh`, `restart.sh`, `update.sh`, `restore.sh` and `rotate-key.sh`.

## Configuration

Everything is set in one file, `config/config.yaml`, which `scripts/run.sh` and `docker/run.sh` write on their first run (every setting and its default is in `config/config.example.yaml`). Nothing reads environment variables. Many settings can also be changed from the Settings screen while the server is running.

The server's state (databases, uploaded files, logs) lives under `~/.config/type-racer/`. Run `scripts/run.sh manage paths` to see the exact locations.

Useful admin commands:

```bash
scripts/run.sh manage list-users
```

```bash
scripts/run.sh manage create-login --name "Grace" --role user
```

```bash
scripts/run.sh config check
```

## Icons

The app icon is drawn in `misc/icon.svg` and rendered to `static/icon.png`. The server builds the favicon, home-screen icons and web manifest from that PNG. After editing the SVG, regenerate it (needs `rsvg-convert`, from `brew install librsvg`):

```bash
misc/icon.sh
```

## Typing passages

Passages are plain JSON under `static/passages/`: `text/<language>.json` for spoken languages and `code/<language>.json` for code, listed in `static/passages/index.json`.

## Project layout

| Path | What it holds |
| --- | --- |
| `app/` | The Python server (Starlette + uvicorn): routes, models, race rooms, MCP |
| `static/` | The single-page front end: HTML, CSS, JavaScript, passages, vendored Bootstrap |
| `config/` | `config.yaml`, UI text in `language.yaml`, API and MCP reference docs |
| `scripts/` | Run, login and maintenance scripts for local use |
| `docker/` | Dockerfile and scripts to build and run the container |
| `misc/` | Icon source and vendoring helpers |

## API

Every screen is backed by a JSON API, documented in [`config/api.md`](config/api.md). The MCP tools are listed in [`config/mcp.md`](config/mcp.md). Create an API key from your Account screen.
