"""Capture synthetic UI references or check them strictly. Requires Pillow.

    python3 scripts/ux_flows/screenshots.py /tmp/baseline
    python3 scripts/ux_flows/screenshots.py /tmp/repeat --against /tmp/baseline

Use fresh output directories and identical Chromium, host fonts and timezone.
Use --channel-tolerance 1 only for single-level raster rounding.
Intentional redesigns need visual review. A pixel change alone does not classify a bug.
"""
import argparse
from pathlib import Path

from PIL import Image, ImageChops

from uxrun import run

SCENES = (
    ("home", "workspace_coherence", "?demo=true#home", '[data-tour="today-meetings"]'),
    ("meetings", "workspace_coherence", "?demo=true#meetings", 'button:has-text("Product sync")'),
    ("projects", "workspace_coherence", "?demo=true#projects", '[data-tour="project-timeline"]'),
    ("meeting", "saved_meeting", "#meeting/e2e-meeting", "[data-transcript-turn]"),
    ("activities", "activities", "#activities", '[data-activity-id="first"]'),
    ("settings", "workspace_coherence", "#settings", "#settings-recordings-dir"),
)


def capture(page, name, ready, output):
    page.clock.set_fixed_time("2026-10-14T12:00:00Z")
    page.emulate_media(reduced_motion="reduce")
    page.reload()
    page.add_style_tag(content="*,*::before,*::after{transition:none!important;animation:none!important}")
    page.locator(ready).first.wait_for()
    page.evaluate("document.fonts.ready")
    for width, height in ((1280, 800), (640, 480)):
        page.set_viewport_size({"width": width, "height": height})
        for theme in ("light", "dark"):
            page.evaluate("theme => document.documentElement.dataset.theme = theme", theme)
            page.screenshot(path=output / f"{name}-{width}-{theme}.png",
                            animations="disabled", caret="hide")


def compare(reference, output, channel_tolerance=0):
    names = {path.name for path in output.glob("*.png")}
    if not names or names != {path.name for path in reference.glob("*.png")}:
        raise SystemExit("Screenshot sets differ or are empty")
    changed = 0
    for name in sorted(names):
        with Image.open(reference / name) as before, Image.open(output / name) as after:
            if before.size != after.size:
                raise SystemExit(f"Viewport mismatch for {name}")
            delta = ImageChops.difference(before.convert("RGB"), after.convert("RGB"))
            red, green, blue = delta.split()
            histogram = ImageChops.lighter(red, ImageChops.lighter(green, blue)).histogram()
            pixels = delta.width * delta.height
            raw = pixels - histogram[0]
            over = sum(histogram[channel_tolerance + 1:])
            print(f"{name} {raw}/{pixels} pixels changed ({100 * raw / pixels:.3f}%), "
                  f"{over} exceed RGB tolerance {channel_tolerance}")
            changed += int(over > 0)
    if changed:
        raise SystemExit(f"Review {changed}/{len(names)} changed screenshots")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("--against", type=Path)
    parser.add_argument("--channel-tolerance", type=int, choices=(0, 1), default=0,
                        help="Maximum allowed difference per RGB channel (default 0, exact match)")
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=False)
    for index, (name, fixture, route, ready) in enumerate(SCENES, start=41):
        run(index, fixture, route, lambda page: capture(page, name, ready, args.output), name)
    if args.against:
        compare(args.against, args.output, args.channel_tolerance)


if __name__ == "__main__":
    main()
