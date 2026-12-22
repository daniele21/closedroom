#!/usr/bin/env bash
# One-shot integration evidence probe. No native build, install or production models.
# Never use the production app or catalog. Only the exact immutable ad-hoc artifact.
set -euo pipefail
CANDIDATE=2835ca0dc9c870f98de8f3cf3da84145d2c8563f
BASE=de0d1809e5f33c6dcc9a43895d81d336c4f2ba62
[[ "$(uname -s)" == Darwin && "$(uname -m)" == arm64 ]]
[[ "$(git rev-parse HEAD)" == "${SOURCE_SHA:?exact central source required}" ]]
# Central checkouts are shallow. Fetch only the immutable public candidate
# object before comparing trees; no credentials or moving refs.
GIT_TERMINAL_PROMPT=0 git fetch --no-tags --depth=1 https://github.com/daniele21/closedroom.git "$CANDIDATE"
[[ "$(git rev-parse "$CANDIDATE^{tree}")" == 37d09e2529ec43db0ebcbb0e2f924e0315703fa8 ]]
[[ "$(git diff --name-only "$CANDIDATE" HEAD)" == ".github/ci/local-test.sh" ]]
[[ "$(git rev-parse HEAD:frontend)" == 6756bd6e521232853ea11a76cd4901ac6d4da6e5 ]]
[[ "$(git rev-parse HEAD:src)" == dd5635448b65eb5b40bffea2574d3505614dee53 ]]
# The artifact location is the exact build supplied by the owner in native evidence;
# do not enumerate other directories or select a newer/production app.
APP="$HOME/Projects/local-asr-server/dist/artifacts/macos-arm64-local-real-environment-app/local-20261222T164537Z-a1a3dc/ClosedRoom-0.2.0-local-20261222T164537Z-a1a3dc-2835ca0dc9c8.app"
echo "PR228_EVIDENCE_ID candidate=$CANDIDATE base=$BASE audit=$(git rev-parse HEAD)"
source .github/ci/setup-browser.sh
RUN_ROOT=$(mktemp -d "${RUNNER_TEMP:?}/closedroom-pr228.XXXXXXXX")
trap 'rm -rf -- "$RUN_ROOT" "$CLOSEDROOM_CI_BROWSER_DIR"' EXIT
mkdir -p "$RUN_ROOT"/{home,cache,tmp}
uv venv --python 3.12 "$RUN_ROOT/venv"
uv pip install --python "$RUN_ROOT/venv/bin/python" \
  playwright==1.62.0 fastapi==0.136.3 httpx==0.28.1 starlette==1.2.1 \
  pydantic==2.13.4 psutil==7.2.2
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
echo "PR228_PLAYWRIGHT_PASS"

# Package proof on the unchanged locally built existing artifact: explicit
# path, validated source and fingerprint, no installation and no file writes
# to the bundle or owner's data. The canonical smoke uses a temporary HOME.
[[ -d "$APP" && ! -L "$APP" ]] || { echo "Exact local ad-hoc artifact unavailable"; exit 2; }
env -i HOME="$RUN_ROOT/home" PATH="$PATH" TMPDIR="$RUN_ROOT/tmp" \
  "$PYTHON" - "$APP" "$CANDIDATE" <<'PY'
import os
from pathlib import Path
import subprocess
import sys
sys.path.insert(0, "scripts")
import local_real_environment_policy as policy
import smoke_packaged_app as smoke
app, revision = Path(sys.argv[1]), sys.argv[2]
assert app.resolve() == app.absolute(), "Artifact path must not use a symlink"
assert app.parent.parent.name == "macos-arm64-local-real-environment-app"
_, manifest = policy.local_manifest_for(app)
source = manifest.get("source", {})
assert policy.revisions_match(revision, str(source.get("revision") or "")), "Artifact revision mismatch"
policy.verify_installed_copy(app, manifest)
subprocess.run(["codesign", "--verify", "--deep", "--strict", str(app)], check=True,
               capture_output=True, timeout=120)
executable = str(smoke.bundle_executable(app))
assert not any(executable in cmd for pid, (_, cmd) in smoke.process_table().items() if pid != os.getpid()), "Test app is already running"
print("PR228_PACKAGED_IDENTITY_VERIFIED", revision, manifest["artifacts"]["app"]["sha256"], flush=True)
PY
# Avoid leaking even synthetic verbose process output into CI; publish
# only bounded fields, and retain no uploaded artifacts.
set +e
env -i HOME="$RUN_ROOT/home" PATH="$PATH" TMPDIR="$RUN_ROOT/tmp" \
  "$PYTHON" scripts/smoke_packaged_app.py --root "$PWD" --app "$APP" \
  --evidence "$RUN_ROOT/packaged-app-smoke.json" >"$RUN_ROOT/smoke.log" 2>&1
rc=$?
set -e
"$PYTHON" - "$RUN_ROOT/packaged-app-smoke.json" "$rc" <<'PY'
import json
from pathlib import Path
import sys
path, rc = Path(sys.argv[1]), int(sys.argv[2])
if not path.is_file():
    raise SystemExit("Package smoke did not produce evidence")
report = json.loads(path.read_text())
fields = ("status", "health_ok", "static_root_loaded", "brand_asset_loaded",
          "menu_bar_brand_asset_loaded", "archive_search_fts5_ok", "runtime_imports_ok",
          "graceful_sigint", "port_closed", "surviving_child_pids", "surviving_executable_pids")
print("PR228_PACKAGED_SMOKE", json.dumps({k: report.get(k) for k in fields}), flush=True)
if rc or report.get("status") != "pass":
    raise SystemExit("Package smoke failed; bounded evidence above")
PY
echo "PR228_INTEGRATION_AUDIT_PASS"
