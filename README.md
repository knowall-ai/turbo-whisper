<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="assets/logo.svg">
    <source media="(prefers-color-scheme: light)" srcset="assets/logo.svg">
    <img alt="Turbo Whisper" src="assets/logo.svg" width="100%">
  </picture>
</p>

[![CodeRabbit Pull Request Reviews](https://img.shields.io/coderabbit/prs/github/knowall-ai/turbo-whisper?label=CodeRabbit+Reviews&labelColor=171717&color=FF570A)](https://coderabbit.ai)

Turbo Whisper is a **free, open source** voice dictation and transcription app for Linux, macOS, and Windows. A SuperWhisper alternative with a beautiful GUI for real-time speech to text (STT). Supports **99 languages** via OpenAI Whisper. Perfect for accessibility, RSI, and hands-free typing.

**Voice dictation** | **Speech to text (STT)** | **Voice typing** | **Transcription** | **Open source** | **Multilingual** | **Hands-free**

![License](https://img.shields.io/badge/license-MIT-blue.svg)
![Python](https://img.shields.io/badge/python-3.10%2B-blue.svg)
![Platform](https://img.shields.io/badge/platform-Linux%20%7C%20macOS%20%7C%20Windows-lightgrey.svg)
![AUR](https://img.shields.io/aur/version/turbo-whisper)
![PPA](https://img.shields.io/badge/PPA-bengweeks%2Fturbo--whisper-orange)

[Screencast_20260122_152835.webm](https://github.com/user-attachments/assets/0d53b4d5-377c-49bb-9463-24cdfdc02946)

## Features

- **Start dropdown** for a toggle shortcut or hold-to-dictate with AltGr, Right Ctrl or Space
- **Waveform visualization** - see your audio levels in real-time with an animated orb
- **OpenAI API compatible** - works with OpenAI Whisper API or self-hosted faster-whisper-server
- **Multilingual** - supports 99 languages via Whisper
- **Auto-type** - transcribed text is typed directly into the focused window
- **Clipboard support** - text is also copied to clipboard
- **System tray** - runs quietly in the background with autostart support
- **Cross-platform** - Linux, macOS, and Windows support
- **Accessibility** - great for RSI, carpal tunnel, or anyone preferring hands-free input

## Perfect for AI CLI Tools

Turbo Whisper is ideal for voice input with terminal-based AI tools:

- **[Claude Code](https://github.com/anthropics/claude-code)** - Anthropic's CLI for Claude
- **[Aider](https://github.com/paul-gauthier/aider)** - AI pair programming in your terminal
- **[GitHub Copilot CLI](https://githubnext.com/projects/copilot-cli)** - Voice commands for git and shell
- **[Open Interpreter](https://github.com/OpenInterpreter/open-interpreter)** - Natural language to code execution
- **Any terminal app** - Works anywhere you can type text

Simply press the hotkey, speak your prompt, and the transcription is typed directly into your terminal.

### Claude Code Integration (Experimental)

> **Note:** This feature is experimental and has limitations. See [issue #23](https://github.com/knowall-ai/turbo-whisper/issues/23) for planned improvements.

When dictating into Claude Code, you may want to wait until Claude finishes responding before typing your text. Turbo Whisper has built-in support for this.

**How it works:**
1. Turbo Whisper runs an HTTP server on `localhost:7878`
2. After transcription, it waits up to 2 seconds for a "ready" signal
3. When Claude Code sends the signal, the text is typed

**Setup:**

1. Enable in your config (`~/.config/turbo-whisper/config.json`):
```json
{
  "claude_integration": true,
  "claude_integration_port": 7878
}
```

2. Create a Claude Code hook at `~/.claude/hooks/post-response.sh`:
```bash
#!/bin/bash
# Signal Turbo Whisper that Claude is ready for input
curl -s -X POST http://localhost:7878/ready > /dev/null 2>&1
```

3. Make it executable:
```bash
chmod +x ~/.claude/hooks/post-response.sh
```

4. Configure Claude Code to run the hook (in `~/.claude/settings.json`):
```json
{
  "hooks": {
    "postResponse": ["~/.claude/hooks/post-response.sh"]
  }
}
```

**Without the hook:** If Claude integration is enabled but no ready signal arrives within 2 seconds, Turbo Whisper skips typing. You can paste from the clipboard if copying is enabled or retrieve the text from Recent Clips.

**To disable:** Set `"claude_integration": false` in your config for immediate typing without waiting.

## Installation

### Ubuntu/Debian (PPA) - Recommended

```bash
sudo add-apt-repository ppa:bengweeks/turbo-whisper
sudo apt update
sudo apt install turbo-whisper
```

### Arch Linux (AUR) - Recommended

```bash
# Using yay
yay -S turbo-whisper

# Using paru
paru -S turbo-whisper
```

### From Source

<details>
<summary>Ubuntu/Debian</summary>

```bash
# Install system dependencies
sudo apt install python3-pyaudio portaudio19-dev xdotool xclip

# Clone and install
git clone https://github.com/knowall-ai/turbo-whisper.git
cd turbo-whisper
python3 -m venv .venv
source .venv/bin/activate
pip install -e .
```

</details>

<details>
<summary>Fedora</summary>

```bash
sudo dnf install python3-pyaudio portaudio-devel xdotool xclip
git clone https://github.com/knowall-ai/turbo-whisper.git
cd turbo-whisper
python3 -m venv .venv
source .venv/bin/activate
pip install -e .
```

</details>

<details>
<summary>Arch Linux (manual)</summary>

```bash
sudo pacman -S python-pyaudio portaudio xdotool xclip
git clone https://github.com/knowall-ai/turbo-whisper.git
cd turbo-whisper
python3 -m venv .venv
source .venv/bin/activate
pip install -e .
```

</details>

### macOS

```bash
# Install Homebrew dependencies
brew install portaudio

# Clone and install
git clone https://github.com/knowall-ai/turbo-whisper.git
cd turbo-whisper
python3 -m venv .venv
source .venv/bin/activate
pip install -e .
```

### Windows

```powershell
# Clone the repository
git clone https://github.com/knowall-ai/turbo-whisper.git
cd turbo-whisper

# Create virtual environment
python -m venv .venv
.venv\Scripts\activate

# Install dependencies
pip install -e .
pip install pyperclip  # Required for Windows clipboard/typing
```

## Configuration

Create `~/.config/turbo-whisper/config.json` (Linux/macOS) or `%APPDATA%\turbo-whisper\config.json` (Windows):

```json
{
  "api_url": "https://api.openai.com/v1/audio/transcriptions",
  "api_key": "sk-your-api-key",
  "hotkey": ["ctrl", "shift", "space"],
  "language": "en",
  "auto_paste": true,
  "copy_to_clipboard": true,
  "typing_delay_ms": 5,
  "waveform_color": "#00ff88",
  "background_color": "#1a1a2e"
}
```

On Linux, selecting a specific PipeWire microphone uses `parec` from
`pulseaudio-utils`. System Default uses PortAudio. Both paths drain buffered
audio on release before sending the clip for transcription.

### Optional settings

Copy [options.example.json](options.example.json) to `options.json` beside
`config.json`, edit the values you need and restart Turbo Whisper. These
settings live separately so older releases can still load your main config.

| Setting | Default | When to change it |
|---|---|---|
| `transcription_timeout` | 30 seconds | Set a read/write timeout from 1 to 600 seconds for long recordings. The connection timeout stays at most five seconds. |
| `push_to_talk` | false | Start with **Hold** for your configured shortcut when there is no saved **Start** selection. The dropdown takes precedence after that. |
| `wayland_evdev` | false | Use keyboard state polling for toggles in native Wayland apps if you already have permission to read the keyboard. |
| `x11_grab` | false | Ask X11 to intercept a toggle shortcut so its letter does not reach the focused window. If the shortcut is taken, the app falls back to the normal listener. |
| `x11_paste_mode` | false | On X11, use clipboard paste for non-US layouts. Requires `copy_to_clipboard`, xclip and xdotool. |
| `x11_paste_hotkey` | `["ctrl", "v"]` | Set to `["ctrl", "shift", "v"]` for terminals that use this paste shortcut. Check the target app accepts it. |
| `show_focused_window` | false | Show the initial window title in the tray tooltip during recording. Titles can include private information. This does not lock the destination. |

On X11 the app tries xdotool first. The Linux evdev typing fallback assumes
a US QWERTY layout. Letter shortcuts using evdev also follow physical US
key positions, which may have different labels on your keyboard.
On Wayland, if the app cannot use uinput, it offers
clipboard paste when copying is enabled. Set `copy_to_clipboard` to `false`
to keep dictation off the clipboard even if typing fails. On macOS, reading
window titles may trigger an Automation permission prompt.

### API Endpoints

Open Settings and enter the transcription URL, API key (if required), and model.
Click **Test** to send a short synthetic recording of “Testing one, two, three”
using the values on screen. This makes a real transcription request, which a
hosted provider may bill. It leaves the microphone, clipboard, and Recent Clips
untouched. Click **Save Settings** to use those values for dictation.
If you change the server hostname, port or protocol, clear or re-enter the API
key before testing or saving. You can edit the key after clicking the eye icon.

Choose a model in Settings. Clearing the field restores `whisper-1`. Turbo
Whisper stores custom models in separate `model-*.txt` files, one per URL.
Keep the model out of `config.json` because older versions discard the whole
configuration when they encounter an unknown field.

**OpenAI API:**
```json
{
  "api_url": "https://api.openai.com/v1/audio/transcriptions",
  "api_key": "sk-your-api-key"
}
```

**Self-hosted faster-whisper-server:**
```json
{
  "api_url": "http://your-server:8000/v1/audio/transcriptions",
  "api_key": ""
}
```

For this example, enter `Systran/faster-whisper-base` in the Model field.

## Usage

```bash
# Activate virtual environment
source .venv/bin/activate  # Linux/macOS
# or
.venv\Scripts\activate     # Windows

# Start the application
turbo-whisper
```

1. Open Turbo Whisper from the tray and choose a shortcut from **Start**.
2. Focus the input you want to dictate into. Hold your chosen key for half a second or press your toggle shortcut once.
3. Speak when the green orb appears. Release the held key or press the toggle shortcut again to stop recording.
4. The orb turns orange during transcription and disappears after text entry. Keep your input focused until then.

With recording storage enabled, only clips with a nonempty transcript are saved.
Wait for transcription to finish before quitting. Closing the app during a
request discards the in-progress recording.

### Dictate a prompt in Codex CLI

Focus the Codex prompt in your terminal, hold **AltGr** if selected, speak,
and release it. Keep the terminal focused while Turbo Whisper transcribes.
Auto-typing replaces line breaks and tabs with spaces in all
applications so a transcript cannot press Enter or Tab. History retains the original formatting. The optional X11 paste mode puts
the single-line version on the clipboard. Other clipboard copies keep the original formatting. Review the prompt before pressing Enter.
If typing fails, check the tray notification before pasting. When clipboard copying is off, use Recent Clips.
For a Codex-only setup, set `"claude_integration": false` in the configuration
file to skip Claude Code readiness checks.

### Keyboard Shortcuts

![Start dropdown showing toggle and hold-to-dictate choices](docs/screenshots/shortcut-picker.png)

| Shortcut | Action |
|----------|--------|
| Ctrl+Shift+Space or Ctrl+Alt+Space | Press once to start and again to finish |
| Hold AltGr (Right Alt) or Right Ctrl | Hold the key alone to speak, then release to finish |
| Hold your configured shortcut | Hold the full combination for half a second and release to finish. Other apps can still receive the shortcut |
| Hold Space | Also passes Space to the focused app, which may repeat spaces or start another voice feature |
| Esc during a hold, or Cancel Recording in the tray | Discard the recording |

Use **−** beside Close to hide the window. Click the tray orb to reopen it with
unsaved edits intact. **Orb sensitivity** adjusts the animation only and leaves
the recorded audio unchanged.

The **Start** dropdown activates one shortcut at a time and saves it immediately.
Quick taps and extra keys pressed before the half-second threshold do not start a hold.
Choose AltGr or Right Ctrl if another program uses Space. On Wayland, hold mode
requires the Linux `evdev` dependency and access to a physical keyboard.

### Custom Hotkey

Edit `hotkey` in your config to add a custom toggle to the **Start** list.
Hold mode is stored separately in `shortcuts.ini` beside `config.json`.
```json
{
  "hotkey": ["ctrl", "alt", "w"]
}
```

Available modifiers: `ctrl`, `shift`, `alt`, `super`

### Autostart on Login

To start Turbo Whisper automatically when you log in:

**Linux (all distros):**
```bash
# Create autostart directory if it doesn't exist
mkdir -p ~/.config/autostart

# Copy the desktop file (if installed via AUR/PPA)
cp /usr/share/applications/turbo-whisper.desktop ~/.config/autostart/

# Or create manually
cat > ~/.config/autostart/turbo-whisper.desktop << 'EOF'
[Desktop Entry]
Name=Turbo Whisper
Exec=turbo-whisper
Type=Application
X-GNOME-Autostart-enabled=true
EOF
```

**macOS:**
- Open System Preferences → Users & Groups → Login Items
- Click + and add Turbo Whisper

**Windows:**
- Press Win+R, type `shell:startup`, press Enter
- Create a shortcut to `turbo-whisper` in that folder

## Self-Hosting Whisper

You can run your own Whisper server for faster, private, and cost-free transcription using [faster-whisper-server](https://github.com/fedirz/faster-whisper-server).

### Hardware Requirements

| Model | VRAM (GPU) | RAM (CPU) | Speed | Accuracy |
|-------|------------|-----------|-------|----------|
| tiny | ~1 GB | ~2 GB | Fastest | Basic |
| base | ~1 GB | ~2 GB | Very fast | Good |
| small | ~2 GB | ~4 GB | Fast | Better |
| medium | ~5 GB | ~8 GB | Moderate | Great |
| large-v3 | ~10 GB | ~16 GB | Slower | Best |

**Recommendations:**
- **GPU with 6+ GB VRAM**: Use `large-v3` for best accuracy
- **GPU with 4 GB VRAM**: Use `small` or `medium`
- **CPU only**: Use `tiny` or `base` (expect slower transcription)

### Quick Start with Docker

```bash
# With NVIDIA GPU (recommended)
docker run --gpus=all -p 8000:8000 \
  -e WHISPER__MODEL=Systran/faster-whisper-large-v3 \
  fedirz/faster-whisper-server:latest-cuda

# With smaller model (less VRAM)
docker run --gpus=all -p 8000:8000 \
  -e WHISPER__MODEL=Systran/faster-whisper-small \
  fedirz/faster-whisper-server:latest-cuda

# CPU only (slower, no GPU required)
docker run -p 8000:8000 \
  -e WHISPER__MODEL=Systran/faster-whisper-base \
  fedirz/faster-whisper-server:latest-cpu
```

### Available Models

Models are downloaded automatically on first use:

| Model ID | Size |
|----------|------|
| `Systran/faster-whisper-tiny` | ~75 MB |
| `Systran/faster-whisper-base` | ~150 MB |
| `Systran/faster-whisper-small` | ~500 MB |
| `Systran/faster-whisper-medium` | ~1.5 GB |
| `Systran/faster-whisper-large-v3` | ~3 GB |

### Persistent Model Cache

To avoid re-downloading models on container restart:

```bash
docker run --gpus=all -p 8000:8000 \
  -v ~/.cache/huggingface:/root/.cache/huggingface \
  -e WHISPER__MODEL=Systran/faster-whisper-large-v3 \
  fedirz/faster-whisper-server:latest-cuda
```

### Configure Turbo Whisper

Update your config to use the self-hosted server:

```json
{
  "api_url": "http://localhost:8000/v1/audio/transcriptions",
  "api_key": ""
}
```

### Verify Server is Running

```bash
curl http://localhost:8000/health
```

## Documentation

For detailed documentation, see the [`docs/`](docs/) directory:

- **[Installation Guide](docs/INSTALLATION.adoc)** - Complete installation instructions for all platforms
- **[Solution Design](docs/SOLUTION_DESIGN.adoc)** - Technical architecture and cross-platform compatibility
- **[Troubleshooting](docs/TROUBLESHOOTING.adoc)** - Common issues and solutions

## Troubleshooting

### Linux: Hotkey conflicts
If Ctrl+Shift+Space conflicts with another application, edit the config:
```json
{
  "hotkey": ["ctrl", "alt", "w"]
}
```

### Windows: PyAudio installation fails
Install the pre-built wheel:
```powershell
pip install pipwin
pipwin install pyaudio
```

### macOS: Accessibility permissions
Grant accessibility permissions to your terminal app in System Preferences → Security & Privacy → Privacy → Accessibility.

For more troubleshooting tips, see [docs/TROUBLESHOOTING.adoc](docs/TROUBLESHOOTING.adoc).

## License

MIT License - see [LICENSE](LICENSE) for details.

## Keywords

Voice dictation Linux, speech to text, STT, voice typing, transcription, transcribe audio, OpenAI Whisper GUI, dictation software, speech recognition, voice input, hands-free typing, accessibility, SuperWhisper alternative, faster-whisper, voice to text CLI, terminal dictation, free open source, multilingual, 99 languages, RSI, carpal tunnel, real-time transcription, local whisper, offline speech recognition, nerd-dictation alternative, voice coding, voice input terminal, how to dictate on Linux, best voice dictation Linux, Ubuntu voice typing, Arch Linux dictation.

## Credits

Inspired by [SuperWhisper](https://superwhisper.com/) for macOS.

Thanks to the contributors who improved dictation and desktop support.

- [mattlgroff](https://github.com/mattlgroff) contributed push-to-talk [#26](https://github.com/knowall-ai/turbo-whisper/pull/26) and Wayland shortcuts [#27](https://github.com/knowall-ai/turbo-whisper/pull/27).
- [RuntimeRacer](https://github.com/RuntimeRacer) contributed adjustable transcription timeouts [#28](https://github.com/knowall-ai/turbo-whisper/pull/28).
- [sourman](https://github.com/sourman) contributed letter shortcuts [#34](https://github.com/knowall-ai/turbo-whisper/pull/34), X11 shortcut interception [#35](https://github.com/knowall-ai/turbo-whisper/pull/35) and xdotool typing [#36](https://github.com/knowall-ai/turbo-whisper/pull/36).
- [marchelo23](https://github.com/marchelo23) contributed the Arch SVG dependency fix [#39](https://github.com/knowall-ai/turbo-whisper/pull/39) and focused window detection [#40](https://github.com/knowall-ai/turbo-whisper/pull/40).
- [CameronWeller](https://github.com/CameronWeller) contributed private, atomic settings saves, keyboard handling improvements and X11 tests from [#41](https://github.com/knowall-ai/turbo-whisper/pull/41).
- [AASanchezA](https://github.com/AASanchezA) contributed layout-independent X11 paste [#42](https://github.com/knowall-ai/turbo-whisper/pull/42).
