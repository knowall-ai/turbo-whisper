# Review grammar locally

Cameron Weller contributed the English editing and validation logic in
[#41](https://github.com/knowall-ai/turbo-whisper/pull/41).

Use a trusted local server with an OpenAI-compatible chat completions endpoint
and JSON schema support. Add these values to `options.json` and restart.

```json
{
  "polish_url": "http://127.0.0.1:8080/v1/chat/completions",
  "polish_model": "your-installed-model"
}
```

Open **Recent Clips → Review**. Edit the draft or press **Polish locally**
to send only that draft to the configured loopback server. Compare both versions
before choosing **Copy draft**. Check names, numbers, punctuation and meaning.
A rejected correction leaves the draft unchanged. Closing discards the draft.
Review never automatically types, updates the clipboard or rewrites history.
