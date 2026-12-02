"""Build the animated dark README banner from docs/architecture/tokens.json.

    python assets/banners/readme/build_banner.py

A boulder rolls up a ramp through reproduce -> fix -> verify and lands on "resolved".
Pure CSS animation, so it plays inside GitHub's <img> rendering and stops under prefers-reduced-motion.
"""
import math
import sys
from html import escape
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
sys.path.insert(0, str(ROOT / "docs" / "architecture"))
from build_diagram import css_tokens  # noqa: E402  (same token pipeline as the diagram)

W, H = 1280, 320
R = 18                                   # boulder radius
A, B = (700, 262), (1170, 106)           # ramp start / top
STEPS = [(0.27, "reproduce"), (0.56, "fix"), (0.84, "verify")]
DUR = 9                                  # seconds per loop

ux, uy = B[0] - A[0], B[1] - A[1]
LENGTH = math.hypot(ux, uy)
ux, uy = ux / LENGTH, uy / LENGTH
nx, ny = uy, -ux                         # normal pointing up-left (away from the ground)


def on_ramp(t, lift=0.0):
    return A[0] + ux * LENGTH * t + nx * lift, A[1] + uy * LENGTH * t + ny * lift


# Keyframe stops (% of the loop) -> position along the ramp (0..1).
STOPS = [(0, 0), (6, 0), (20, .27), (27, .27), (41, .56), (48, .56), (62, .84), (69, .84), (77, 1), (93, 1)]


def boulder_keyframes():
    rows = []
    for pct, t in STOPS:
        x, y = on_ramp(t, R)
        deg = math.degrees(LENGTH * t / R)
        rows.append(f"  {pct}% {{ transform: translate({x:.1f}px, {y:.1f}px) rotate({deg:.0f}deg); opacity: 1; }}")
    x, y = on_ramp(1, R)
    end = math.degrees(LENGTH / R)
    rows.append(f"  97%, 100% {{ transform: translate({x:.1f}px, {y:.1f}px) rotate({end:.0f}deg); opacity: 0; }}")
    rows.insert(0, f"  0% {{ opacity: 0; }}")
    return "@keyframes roll {\n" + "\n".join(rows) + "\n}"


def step_keyframes(i):
    # A step lights up when the boulder arrives (the end of its rolling segment) and resets with the loop.
    arrive = [20, 41, 62][i]
    return (f"@keyframes lit{i} {{ 0%, {arrive - 1}% {{ fill: var(--banner-step); }} "
            f"{arrive}%, 93% {{ fill: var(--banner-step-{i}); }} 97%, 100% {{ fill: var(--banner-step); }} }}")


STYLES = f"""
.bg {{ fill: url(#bg); }}
.glow-a {{ fill: var(--banner-glow-a); }}
.glow-b {{ fill: var(--banner-glow-b); }}
.glow-c {{ fill: var(--banner-glow-c); }}
.kicker {{ font: var(--weight-kicker) var(--size-banner-kicker) var(--font-ui); fill: var(--banner-kicker);
          letter-spacing: .14em; }}
.headline {{ font: var(--weight-banner-headline) var(--size-banner-headline) var(--font-code); fill: url(#headline); }}
.body {{ font: var(--size-banner-body) var(--font-ui); fill: var(--banner-body); }}
.body-sm {{ font: var(--size-banner-cta) var(--font-ui); fill: var(--banner-body); }}
.rule {{ stroke: var(--banner-rule); stroke-width: var(--stroke-frame); }}
.ground {{ fill: url(#ramp); opacity: .14; }}
.ramp {{ stroke: url(#ramp); stroke-width: 5; stroke-linecap: round; }}
.step-dot {{ stroke: var(--banner-bg); stroke-width: 3; }}
.step-label {{ font: var(--weight-strong) var(--size-banner-term) var(--font-code); fill: var(--banner-step); }}
.boulder {{ fill: url(#boulder); }}
.boulder-mark {{ stroke: var(--banner-boulder-mark); stroke-width: 2.5; stroke-linecap: round; }}
.pill {{ fill: var(--banner-pill-bg); stroke: var(--banner-pill-stroke); stroke-width: var(--stroke-node); }}
.pill-text {{ font: var(--weight-strong) var(--size-banner-term) var(--font-code); fill: var(--banner-pill-text); }}

.roller {{ transform-origin: 0 0; animation: roll {DUR}s cubic-bezier(.45, 0, .35, 1) infinite; }}
{"".join(f".dot{i} {{ animation: lit{i} {DUR}s linear infinite; }}" for i in range(3))}
.resolved {{ animation: pop {DUR}s ease-out infinite; transform-box: fill-box; transform-origin: center; }}
{boulder_keyframes()}
{chr(10).join(step_keyframes(i) for i in range(3))}
@keyframes pop {{ 0%, 76% {{ opacity: 0; transform: translateY(8px); }} 80%, 93% {{ opacity: 1; transform: none; }}
                 97%, 100% {{ opacity: 0; }} }}

@media (prefers-reduced-motion: reduce) {{
  .roller, .dot0, .dot1, .dot2, .resolved {{ animation: none; }}
  .roller {{ transform: translate({on_ramp(1, R)[0]:.1f}px, {on_ramp(1, R)[1]:.1f}px); }}
{"".join(f"  .dot{i} {{ fill: var(--banner-step-{i}); }}" + chr(10) for i in range(3))}
}}
"""


def build() -> str:
    o = [f'<rect width="{W}" height="{H}" class="bg"/>',
         # soft colour glows behind the copy and the ramp
         '<g filter="url(#blur)" opacity=".35">'
         '<circle cx="180" cy="40" r="120" class="glow-a"/>'
         '<circle cx="560" cy="300" r="110" class="glow-b"/>'
         '<circle cx="1180" cy="60" r="110" class="glow-c"/></g>']

    # copy (left column, inside the central safe zone)
    o.append('<text x="96" y="104" class="kicker">AUTONOMOUS GITHUB ISSUE RESOLVER</text>')
    o.append('<text x="92" y="166" class="headline">sisyphus</text>')
    o.append('<text x="96" y="210" class="body">Turns a GitHub issue into a verified pull request.</text>')
    o.append('<text x="96" y="242" class="body-sm">Reproduce the bug, fix it in a Docker sandbox, prove it with tests.</text>')
    o.append('<line x1="640" y1="64" x2="640" y2="256" class="rule"/>')

    # ground under the ramp, then the ramp itself
    o.append(f'<path d="M{A[0]},{A[1]} L{B[0]},{B[1]} L{B[0]},{A[1]} Z" class="ground"/>')
    o.append(f'<line x1="{A[0]}" y1="{A[1]}" x2="{B[0]}" y2="{B[1]}" class="ramp"/>')

    for i, (t, label) in enumerate(STEPS):
        x, y = on_ramp(t)
        o.append(f'<circle cx="{x:.1f}" cy="{y:.1f}" r="7" class="step-dot dot{i}"/>')
        lx, ly = on_ramp(t, -30)
        o.append(f'<text x="{lx:.1f}" y="{ly:.1f}" class="step-label dot{i}" text-anchor="middle">'
                 f'{i + 1} · {escape(label)}</text>')

    # "resolved" pill above the top of the ramp
    px, py = B[0] - 196, B[1] - 58   # left of the summit, inside the right safe zone
    o.append(f'<g class="resolved"><rect x="{px}" y="{py}" width="140" height="32" rx="16" class="pill"/>'
             f'<text x="{px + 70}" y="{py + 21}" class="pill-text" text-anchor="middle">✓ resolved</text></g>')

    # boulder: drawn at the origin, moved by the .roller animation
    o.append('<g class="roller">'
             f'<circle r="{R}" class="boulder"/>'
             f'<line x1="0" y1="{-R + 6}" x2="0" y2="-2" class="boulder-mark"/></g>')

    return f"""<svg xmlns="http://www.w3.org/2000/svg" width="{W}" height="{H}" viewBox="0 0 {W} {H}" role="img" aria-labelledby="t d">
<title id="t">sisyphus</title>
<desc id="d">sisyphus, an autonomous GitHub issue resolver. A boulder rolls up a ramp through three steps, reproduce, fix and verify, and reaches the top marked resolved.</desc>
<defs>
<linearGradient id="bg" x1="0" y1="0" x2="1" y2="1">
  <stop offset="0" style="stop-color: var(--banner-bg-start)"/><stop offset=".55" style="stop-color: var(--banner-bg-mid)"/>
  <stop offset="1" style="stop-color: var(--banner-bg-end)"/></linearGradient>
<linearGradient id="headline" x1="0" y1="0" x2="1" y2="0">
  <stop offset="0" style="stop-color: var(--banner-headline-start)"/><stop offset="1" style="stop-color: var(--banner-headline-end)"/></linearGradient>
<linearGradient id="ramp" gradientUnits="userSpaceOnUse" x1="{A[0]}" y1="{A[1]}" x2="{B[0]}" y2="{B[1]}">
  <stop offset="0" style="stop-color: var(--banner-step-0)"/><stop offset=".5" style="stop-color: var(--banner-step-1)"/>
  <stop offset=".8" style="stop-color: var(--banner-step-2)"/><stop offset="1" style="stop-color: var(--banner-ramp-end)"/></linearGradient>
<radialGradient id="boulder" cx=".35" cy=".3" r=".8">
  <stop offset="0" style="stop-color: var(--banner-boulder-start)"/><stop offset="1" style="stop-color: var(--banner-boulder-end)"/></radialGradient>
<filter id="blur" x="-50%" y="-50%" width="200%" height="200%"><feGaussianBlur stdDeviation="40"/></filter>
<style>
{css_tokens("dark")}
{STYLES}
</style></defs>
{chr(10).join(o)}
</svg>
"""


if __name__ == "__main__":
    path = HERE / "sisyphus-1280x320.svg"
    path.write_text(build())
    print(f"wrote {path.relative_to(ROOT)}")
