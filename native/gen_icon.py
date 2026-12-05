"""Generate crisp multi-resolution Windows ICO from 16_cli_visor_terminal.svg geometry (4x supersampled)."""
from __future__ import annotations

import math
from pathlib import Path
from PIL import Image, ImageDraw


def _lerp_color(c0: tuple[int, int, int], c1: tuple[int, int, int], t: float) -> tuple[int, int, int]:
    t = max(0.0, min(1.0, t))
    return (
        int(round(c0[0] + (c1[0] - c0[0]) * t)),
        int(round(c0[1] + (c1[1] - c0[1]) * t)),
        int(round(c0[2] + (c1[2] - c0[2]) * t)),
    )


def _arc_points(cx: float, cy: float, r: float, a0_deg: float, a1_deg: float, steps: int = 32) -> list[tuple[float, float]]:
    pts = []
    for i in range(steps + 1):
        a = math.radians(a0_deg + (a1_deg - a0_deg) * (i / steps))
        pts.append((cx + r * math.cos(a), cy + r * math.sin(a)))
    return pts


def _draw_thick_polyline(draw: ImageDraw.ImageDraw, pts: list[tuple[float, float]], color: tuple[int, int, int, int], width: float) -> None:
    r = width / 2.0
    for i in range(len(pts) - 1):
        x0, y0 = pts[i]
        x1, y1 = pts[i + 1]
        dx, dy = x1 - x0, y1 - y0
        dist = math.hypot(dx, dy)
        if dist < 1e-6:
            continue
        nx, ny = -dy / dist * r, dx / dist * r
        draw.polygon(
            [(x0 + nx, y0 + ny), (x1 + nx, y1 + ny), (x1 - nx, y1 - ny), (x0 - nx, y0 - ny)],
            fill=color,
        )
    for x, y in pts:
        draw.ellipse([x - r, y - r, x + r, y + r], fill=color)


def render_visor_icon(size: int = 1024) -> Image.Image:
    s = size / 256.0
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))

    # 1. Background rounded rect (12,12,232,232, rx=54) with diagonal linear gradient #111318 -> #050608
    grad = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    gpx = grad.load()
    c0, c1 = (0x11, 0x13, 0x18), (0x05, 0x06, 0x08)
    x0, y0, x1, y1 = 12 * s, 12 * s, 244 * s, 244 * s
    span = (x1 - x0) + (y1 - y0)
    for y in range(int(y0) - 2, min(size, int(y1) + 3)):
        for x in range(int(x0) - 2, min(size, int(x1) + 3)):
            t = ((x - x0) + (y - y0)) / span
            r, g, b = _lerp_color(c0, c1, t)
            gpx[x, y] = (r, g, b, 255)

    mask = Image.new("L", (size, size), 0)
    md = ImageDraw.Draw(mask)
    md.rounded_rectangle([12 * s, 12 * s, 244 * s, 244 * s], radius=54 * s, fill=255)
    img.paste(grad, (0, 0), mask)

    draw = ImageDraw.Draw(img)
    # Outer stroke #22C55E width 4
    draw.rounded_rectangle(
        [12 * s, 12 * s, 244 * s, 244 * s],
        radius=54 * s,
        outline=(0x22, 0xC5, 0x5E, 255),
        width=max(1, int(round(4.0 * s))),
    )

    # 2. Visor Terminal Frame path:
    # M62 74 H194 A30 30 0 0 1 224 104 V148 A30 30 0 0 1 194 178 H154
    # L138 158 A12 12 0 0 0 118 158 L102 178 H62 A30 30 0 0 1 32 148 V104 A30 30 0 0 1 62 74 Z
    visor_pts: list[tuple[float, float]] = []
    visor_pts.extend(_arc_points(194 * s, 104 * s, 30 * s, -90, 0, 28))
    visor_pts.extend(_arc_points(194 * s, 148 * s, 30 * s, 0, 90, 28))
    visor_pts.append((154 * s, 178 * s))
    # Nose bridge: L138 158 then A12 12 sweep=0 to (118, 158)
    # Chord from (138,158) to (118,158) has half-length 10, radius 12 -> center at (128, 158 + sqrt(44)) = (128, 164.633)
    dy_c = math.sqrt(12.0 * 12.0 - 10.0 * 10.0)
    ang = math.degrees(math.atan2(-dy_c, 10.0))  # ~ -33.56 deg
    visor_pts.extend(_arc_points(128 * s, (158.0 + dy_c) * s, 12 * s, ang, -180.0 - ang, 24))
    visor_pts.append((102 * s, 178 * s))
    visor_pts.extend(_arc_points(62 * s, 148 * s, 30 * s, 90, 180, 28))
    visor_pts.extend(_arc_points(62 * s, 104 * s, 30 * s, 180, 270, 28))

    draw.polygon(visor_pts, fill=(0x0D, 0x19, 0x12, 255))
    _draw_thick_polyline(draw, visor_pts + [visor_pts[0]], (0x4A, 0xDE, 0x80, 255), 5.5 * s)

    # 3. Prompt '>' in Left Eye: polyline (68,108) -> (98,126) -> (68,144), stroke #4ADE80 width 11
    _draw_thick_polyline(
        draw,
        [(68 * s, 108 * s), (98 * s, 126 * s), (68 * s, 144 * s)],
        (0x4A, 0xDE, 0x80, 255),
        11.0 * s,
    )

    # 4. Cursor '_' in Right Eye: line (146,142) -> (188,142), stroke #22D3EE width 11
    _draw_thick_polyline(
        draw,
        [(146 * s, 142 * s), (188 * s, 142 * s)],
        (0x22, 0xD3, 0xEE, 255),
        11.0 * s,
    )

    # 5. Top Mini Status LEDs
    leds = [
        (96, 48, (0x4A, 0xDE, 0x80, 255)),
        (128, 48, (0x22, 0xD3, 0xEE, 255)),
        (160, 48, (0x47, 0x55, 0x69, 255)),
    ]
    for cx, cy, col in leds:
        r = 5.0 * s
        draw.ellipse([cx * s - r, cy * s - r, cx * s + r, cy * s + r], fill=col)

    return img


def main() -> None:
    out_dir = Path(__file__).resolve().parent
    hi = render_visor_icon(1024)
    png_256 = hi.resize((256, 256), Image.Resampling.LANCZOS)
    png_path = out_dir / "xrbench_icon_256.png"
    ico_path = out_dir / "xrbench.ico"
    png_256.save(png_path, format="PNG")
    hi.save(
        ico_path,
        format="ICO",
        sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)],
    )
    print(f"Generated {ico_path} ({ico_path.stat().st_size} bytes) and {png_path}")


if __name__ == "__main__":
    main()
