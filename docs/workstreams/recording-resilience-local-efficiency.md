# Recording reliability and local efficiency

PRODUCT_FEATURE · ITERATION · STRONG minimum · AGENT_LOCAL + REMOTE_AUTOMATED + REAL_ENVIRONMENT

Goal: preserve speech and avoid repeating work after interruption without adding a resident service or network path.

1. ACTIVE — Native capture: detect sustained silence per source, one advisory per episode, no auto-stop. Test reset and independent tracks. Verify Bluetooth, USB, mute, disk pressure and sleep on installed Mac.
2. ACTIVE — ASR: reuse only completed compatible windows after interruption through bounded local cache. Check invalidation, timestamp alignment, progress, cancellation and restart.
3. ACTIVE — Apple Silicon: compare native metering and offline FluidAudio against existing baseline. Keep defaults until quality, wall time, RSS and energy agree on representative Italian audio.

Risks: false alarms, stale text, new dependencies and resource contention. Preserve source files, recording priority, model choice and explicit downloads. No cloud fallback. Require selector gates and affected UI journeys before integration.
