# ClosedRoom workspace journeys

Run from the repository root with the frontend dependencies installed, Node and Python Playwright with Chromium available. Use a disposable output directory. Set `CHROME_BINARY` to an existing Chromium executable to use it instead of the Playwright download.

```sh
export UXBUILD="$(mktemp -d)"
(cd frontend && pnpm exec vite build --outDir "$UXBUILD")
python3 scripts/ux_flows/run_all.py
```

Each module also runs independently, for example `python3 scripts/ux_flows/meeting.py`. The runner checks unique coverage of IDs 1–29 plus the responsive matrix (30). A failed assertion stops its module and fails the aggregate run.

The tests reuse the existing browser fixtures in loopback-only mode with synthetic content. They do not start a production service or use a real meeting catalog. The settings test simulates a storage preference, without cloud access. The detection scenario begins at the notification handoff. The media tests use generated WAV data. These probes complement the repository's full-media browser journeys. Native notifications, VoiceOver, WKWebView, microphone access and inference still require Mac evidence.
