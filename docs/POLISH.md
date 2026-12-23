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

## Insert a reviewed clip in LibreOffice Writer

Install LibreOffice Writer with Python UNO support (python3-uno on Ubuntu).
Enable `"writer_enabled": true` in options.json and restart. This also enables
Review without requiring a grammar model.

1. Place the caret in an editable Writer document with no text selected.
2. Open **Recent Clips → Review**. Confirm that the intended document is active
   in LibreOffice and press **Insert in Writer**.
3. Edit the draft and press **Update Writer** to replace only that same range.

The connection uses a private UNO pipe. Moving the caret does not redirect an
update. If the range changed or the document closed, inspect the document
before trying again. Closing Review ends the connection and leaves the document
open. Save the document yourself. Insertion never uses simulated keyboard input.

Run the optional integration test with
`TURBO_WHISPER_TEST_WRITER=1 python -m pytest tests/test_writer_integration.py`.
It creates a temporary LibreOffice profile and disposable documents.
