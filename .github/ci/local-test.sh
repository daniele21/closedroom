#!/usr/bin/env bash
# Synthetic one-shot Playwright audit. No app build, signing, install, real model, or user data.
set -euo pipefail
CANDIDATE="4f189826570554eece6dd44783264abb8eaccdeb"
[[ "$(uname -s)" == Darwin && "$(uname -m)" == arm64 ]]
[[ "$(git rev-parse HEAD)" == "${SOURCE_SHA:?exact central source required}" ]]
GIT_TERMINAL_PROMPT=0 git fetch --no-tags --depth=1 https://github.com/daniele21/closedroom.git "$CANDIDATE"
[[ "$(git rev-parse "$CANDIDATE^{tree}")" == "acb018afd01824ebcdeb66340f63121587b43abf" ]]
[[ "$(git diff --name-only "$CANDIDATE" HEAD)" == ".github/ci/local-test.sh" ]]
echo "FFMPEG_HOTFIX_PLAYWRIGHT_ID candidate=$CANDIDATE audit=$(git rev-parse HEAD)"
source .github/ci/setup-browser.sh
RUN_ROOT=$(mktemp -d "${RUNNER_TEMP:?}/closedroom-ffmpeg-audit.XXXXXXXX")
trap 'rm -rf -- "$RUN_ROOT" "$CLOSEDROOM_CI_BROWSER_DIR"' EXIT
mkdir -p "$RUN_ROOT"/{home,cache,tmp}
uv venv --python 3.12 "$RUN_ROOT/venv"
uv pip install --python "$RUN_ROOT/venv/bin/python" playwright==1.62.0 fastapi==0.136.3 httpx==0.28.1 starlette==1.2.1 pydantic==2.13.4 psutil==7.2.2
PYTHON="$RUN_ROOT/venv/bin/python"
export HOME="$RUN_ROOT/home" XDG_CACHE_HOME="$RUN_ROOT/cache" TMPDIR="$RUN_ROOT/tmp"
export CLOSEDROOM_DEV_PROFILE=1 PYTHONPATH="$PWD/src"
export UXBUILD="$RUN_ROOT/build"
pnpm --dir frontend install --frozen-lockfile
(cd frontend; pnpm exec vite build --outDir "$UXBUILD")
"$PYTHON" scripts/ux_flows/run_all.py
"$PYTHON" scripts/ux_flows/stress.py
"$PYTHON" scripts/ux_flows/recovery.py
"$PYTHON" scripts/ux_flows/progress.py
node scripts/ux_flows/query_cache.mjs
node scripts/ux_flows/locales.mjs
echo "FFMPEG_HOTFIX_PLAYWRIGHT_PASS"

# Reproduce the reported loader fault on the currently installed app only.
# Execute its bundled FFmpeg on one synthetic WAV; never launch the app or use catalog/models.
# The installed app may have changed: this is negative diagnostic evidence, not candidate proof.
INSTALLED="/Applications/ClosedRoom.app"
if [[ -d "$INSTALLED" && ! -L "$INSTALLED" ]]; then
  set +e
  env -i HOME="$RUN_ROOT/home" PATH="/usr/bin:/bin:/usr/sbin:/sbin" TMPDIR="$RUN_ROOT/tmp" \
    "$PYTHON" scripts/smoke_packaged_app.py --app "$INSTALLED" --media-only \
    --evidence "$RUN_ROOT/old-media.json" >"$RUN_ROOT/old-media.log" 2>&1
  rc=$?
  set -e
  "$PYTHON" - "$RUN_ROOT/old-media.json" "$rc" <<'PY'
import json
from pathlib import Path
import sys
p=Path(sys.argv[1])
r=json.loads(p.read_text()) if p.is_file() else {}
error=str((r.get("bundled_audio_decode_probe") or {}).get("error") or "")
print("OLD_INSTALLED_MEDIA_DIAGNOSTIC", json.dumps({
    "exit":int(sys.argv[2]),
    "media_ok":r.get("bundled_audio_decode_ok"),
    "dyld_symbol_fault": "dyld" in error and "Symbol not found" in error,
    "av_strstart": "_av_strstart" in error,
}), flush=True)
PY
fi
echo "FFMPEG_HOTFIX_AUDIT_PASS"
