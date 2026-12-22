#!/usr/bin/env bash
# Benchmark-only source-owned lane on a disposable, unmerged audit branch.
# Never install/launch ClosedRoom.app, run models, access the production catalog,
# change runner services, or publish artifacts. The exact candidate receives
# its standard local-ci/mac gate independently.
set -euo pipefail
[[ "$(uname -s)" == Darwin && "$(uname -m)" == arm64 ]] || exit 2
[[ "$(git rev-parse HEAD)" == "${SOURCE_SHA:?central exact source required}" ]] || exit 2
for cmd in uv pnpm node git curl jq unzip; do command -v "$cmd" >/dev/null || exit 2; done
BASE=de0d1809e5f33c6dcc9a43895d81d336c4f2ba62
CANDIDATE=cd5be83058fff43b1b4853237ac93fc4b6932a22
BASE_TREE=b03394279d7a502d81a90d29e330f5b0905f12f0
CANDIDATE_TREE=6756bd6e521232853ea11a76cd4901ac6d4da6e5
export GIT_TERMINAL_PROMPT=0
# Public source, pinned SHAs, no credential reuse or moving branches.
git fetch --no-tags --depth=1 https://github.com/daniele21/closedroom.git "$BASE" "$CANDIDATE"
[[ "$(git rev-parse "$BASE:frontend")" == "$BASE_TREE" ]]
[[ "$(git rev-parse "$CANDIDATE:frontend")" == "$CANDIDATE_TREE" ]]
[[ "$(git rev-parse HEAD:frontend)" == "$CANDIDATE_TREE" ]]
git diff --exit-code "$CANDIDATE" HEAD -- src frontend
allowed=$'.github/ci/local-test.sh\n.github/ci/tasks/workspace-benchmark.sh\nscripts/ux_flows/mac_runner_benchmark.py'
[[ "$(git diff --name-only "$CANDIDATE" HEAD)" == "$allowed" ]] || { echo "Unexpected benchmark source changes"; exit 2; }
# The setup-browser script creates a private official CfT download only.
source .github/ci/setup-browser.sh
RUN_ROOT=$(mktemp -d "${RUNNER_TEMP:?}/closedroom-perf.XXXXXXXX")
trap 'rm -rf -- "$RUN_ROOT" "$CLOSEDROOM_CI_BROWSER_DIR"' EXIT
mkdir -p "$RUN_ROOT"/{base,candidate,home,cache,tmp}
git archive "$BASE" frontend | tar -xf - -C "$RUN_ROOT/base"
git archive "$CANDIDATE" frontend | tar -xf - -C "$RUN_ROOT/candidate"
echo "MAC_BENCH_REVISIONS dev=$BASE candidate=$CANDIDATE harness=$(git rev-parse HEAD)"
# Benchmark dependencies are job-owned, not global installations or app deps.
uv venv --python 3.12 "$RUN_ROOT/venv"
uv pip install --python "$RUN_ROOT/venv/bin/python" \
  playwright==1.62.0 fastapi==0.136.3 httpx==0.28.1 starlette==1.2.1 \
  pydantic==2.13.4 psutil==7.2.2
export HOME="$RUN_ROOT/home" XDG_CACHE_HOME="$RUN_ROOT/cache" TMPDIR="$RUN_ROOT/tmp"
export CLOSEDROOM_DEV_PROFILE=1
export PYTHONPATH="$PWD/src"
export UXBUILD="$RUN_ROOT/candidate-build"
for variant in base candidate; do
  (cd "$RUN_ROOT/$variant/frontend"; pnpm install --frozen-lockfile; pnpm exec vite build --outDir "$RUN_ROOT/$variant-build")
done
# Node fixture modules resolve dependencies from the candidate's tested tree,
# not the user's installed application.
pnpm --dir frontend install --frozen-lockfile
python="$RUN_ROOT/venv/bin/python"
# No concurrent benchmark suites; interleave exact dev and candidate samples.
"$python" scripts/ux_flows/mac_runner_benchmark.py --baseline "$RUN_ROOT/base-build" \
  --repeats 3 --project-cycles 100 --page-cycles 180 --output "$RUN_ROOT/metrics.json"
echo "MAC_BENCHMARK_MEASUREMENT_COMPLETE"
"$python" scripts/ux_flows/run_all.py
node scripts/ux_flows/query_cache.mjs
echo "MAC_BENCHMARK_ONLY_PASS (separate from exact candidate source gate)"
