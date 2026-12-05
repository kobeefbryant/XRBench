"""Stereo eye-mismatch and temporal flicker analyzer (pure Pillow + stdlib).

Designed to quantify two classic VR rendering bugs without filming through lenses:
1. Stereo eye mismatch (e.g. glass/SSR/refraction rendering differently in L vs R eye).
2. Temporal flickering (high-frequency pixel oscillation across consecutive burst frames).
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from PIL import Image, ImageChops, ImageDraw, ImageStat


def split_sbs(img: Image.Image) -> tuple[Image.Image, Image.Image]:
    """Split a side-by-side stereo image into (left_eye, right_eye) RGB images."""
    rgb = img.convert("RGB")
    w, h = rgb.size
    half = w // 2
    if half < 16:
        raise ValueError(f"Image too narrow to be side-by-side stereo: {w}x{h}")
    return rgb.crop((0, 0, half, h)), rgb.crop((w - half, 0, w, h))


def _find_best_horizontal_shift(
    left_small: Image.Image, right_small: Image.Image, max_shift: int = 24
) -> tuple[int, float]:
    """Find global horizontal parallax shift dx minimizing L-vs-R L1 error."""
    w, h = left_small.size
    lg = left_small.convert("L")
    rg = right_small.convert("L")
    best_dx = 0
    best_err = float("inf")
    margin = min(max_shift, w // 6)
    for dx in range(-margin, margin + 1):
        if dx >= 0:
            crop_l = lg.crop((dx, 0, w, h))
            crop_r = rg.crop((0, 0, w - dx, h))
        else:
            crop_l = lg.crop((0, 0, w + dx, h))
            crop_r = rg.crop((-dx, 0, w, h))
        diff = ImageChops.difference(crop_l, crop_r)
        err = ImageStat.Stat(diff).mean[0]
        if err < best_err:
            best_err = err
            best_dx = dx
    return best_dx, best_err


def _heat_color(val: float) -> tuple[int, int, int]:
    """Map normalized intensity 0..1 to black -> blue -> yellow -> red."""
    v = max(0.0, min(1.0, val))
    if v < 0.33:
        t = v / 0.33
        return (0, int(60 * t), int(255 * t))
    if v < 0.66:
        t = (v - 0.33) / 0.33
        return (int(255 * t), int(60 + 195 * t), int(255 * (1.0 - t)))
    t = (v - 0.66) / 0.34
    return (255, int(255 * (1.0 - t)), 0)


def _render_heatmap(gray_diff: Image.Image, gain: float = 4.0) -> Image.Image:
    w, h = gray_diff.size
    src = gray_diff.tobytes()
    lut = [_heat_color((i * gain) / 255.0) for i in range(256)]
    out = bytearray(w * h * 3)
    for idx, px in enumerate(src):
        r, g, b = lut[px]
        o = idx * 3
        out[o] = r
        out[o + 1] = g
        out[o + 2] = b
    return Image.frombytes("RGB", (w, h), bytes(out))


def analyze_stereo_image(
    image_path: Path | str,
    out_dir: Path | str | None = None,
    *,
    grid_size: int = 12,
    mismatch_threshold: float = 18.0,
) -> dict[str, Any]:
    """Analyze a side-by-side stereo screenshot for L/R eye rendering discrepancies."""
    path = Path(image_path)
    with Image.open(path) as im:
        left, right = split_sbs(im)

    analysis_w = min(320, left.width)
    analysis_h = max(16, int(left.height * (analysis_w / left.width)))
    ls = left.resize((analysis_w, analysis_h), Image.Resampling.BILINEAR)
    rs = right.resize((analysis_w, analysis_h), Image.Resampling.BILINEAR)

    best_dx, _ = _find_best_horizontal_shift(ls, rs)
    if best_dx >= 0:
        al = ls.crop((best_dx, 0, analysis_w, analysis_h))
        ar = rs.crop((0, 0, analysis_w - best_dx, analysis_h))
    else:
        al = ls.crop((0, 0, analysis_w + best_dx, analysis_h))
        ar = rs.crop((-best_dx, 0, analysis_w, analysis_h))

    diff_rgb = ImageChops.difference(al, ar)
    diff_gray = diff_rgb.convert("L")
    stat_l = ImageStat.Stat(al.convert("L"))
    stat_r = ImageStat.Stat(ar.convert("L"))
    stat_d = ImageStat.Stat(diff_gray)

    hist = diff_gray.histogram()
    total_px = max(1, sum(hist))
    high_diff_px = sum(hist[int(mismatch_threshold):])
    severe_diff_px = sum(hist[40:])

    # Per-cell hotspot scan
    cw = max(1, diff_gray.width // grid_size)
    ch = max(1, diff_gray.height // grid_size)
    hotspots: list[dict[str, Any]] = []
    for gy in range(grid_size):
        for gx in range(grid_size):
            box = (gx * cw, gy * ch, min(diff_gray.width, (gx + 1) * cw), min(diff_gray.height, (gy + 1) * ch))
            if box[2] <= box[0] or box[3] <= box[1]:
                continue
            cell_mean = ImageStat.Stat(diff_gray.crop(box)).mean[0]
            if cell_mean >= mismatch_threshold:
                hotspots.append({
                    "cell": [gx, gy],
                    "norm_box": [
                        round(box[0] / diff_gray.width, 3),
                        round(box[1] / diff_gray.height, 3),
                        round(box[2] / diff_gray.width, 3),
                        round(box[3] / diff_gray.height, 3),
                    ],
                    "mean_diff": round(cell_mean, 2),
                })
    hotspots.sort(key=lambda x: x["mean_diff"], reverse=True)

    result: dict[str, Any] = {
        "source": str(path),
        "eye_size": [left.width, left.height],
        "aligned_dx_at_analysis_scale": best_dx,
        "left_mean_luma": round(stat_l.mean[0], 2),
        "right_mean_luma": round(stat_r.mean[0], 2),
        "luma_bias_r_minus_l": round(stat_r.mean[0] - stat_l.mean[0], 2),
        "mean_abs_diff": round(stat_d.mean[0], 2),
        "rms_diff": round(stat_d.rms[0], 2),
        "mismatch_fraction": round(high_diff_px / total_px, 4),
        "severe_mismatch_fraction": round(severe_diff_px / total_px, 4),
        "hotspot_count": len(hotspots),
        "top_hotspots": hotspots[:10],
        "stereo_mismatch_detected": bool(
            (high_diff_px / total_px) >= 0.015 or (hotspots and hotspots[0]["mean_diff"] >= 28.0)
        ),
    }

    if out_dir is not None:
        od = Path(out_dir)
        od.mkdir(parents=True, exist_ok=True)
        heat = _render_heatmap(diff_gray, gain=4.5)
        draw = ImageDraw.Draw(heat)
        for hs in hotspots[:5]:
            x0, y0, x1, y1 = hs["norm_box"]
            draw.rectangle(
                [x0 * heat.width, y0 * heat.height, x1 * heat.width, y1 * heat.height],
                outline=(255, 255, 255),
                width=1,
            )
        panel = Image.new("RGB", (al.width * 3, al.height))
        panel.paste(al, (0, 0))
        panel.paste(ar, (al.width, 0))
        panel.paste(heat, (al.width * 2, 0))
        vis_path = od / f"{path.stem}_stereo_diff.png"
        panel.save(vis_path)
        rep_path = od / f"{path.stem}_stereo_report.json"
        result["visual_diff"] = str(vis_path)
        result["report_json"] = str(rep_path)
        rep_path.write_text(json.dumps(result, indent=2, ensure_ascii=False), encoding="utf-8")

    return result


def _analyze_eye_sequence(frames: list[Image.Image], osc_threshold: int = 12) -> tuple[dict[str, Any], Image.Image]:
    """Compute temporal delta and sign-alternating flicker score for one eye sequence."""
    w, h = frames[0].size
    n = len(frames)
    raw = [f.convert("L").tobytes() for f in frames]
    total_px = w * h

    step_means: list[float] = []
    osc_counts = [0] * total_px
    max_delta = [0] * total_px

    for t in range(1, n):
        prev_b = raw[t - 1]
        curr_b = raw[t]
        s_abs = 0
        for i in range(total_px):
            d = abs(curr_b[i] - prev_b[i])
            s_abs += d
            if d > max_delta[i]:
                max_delta[i] = d
        step_means.append(s_abs / max(1, total_px))

    # Sign-reversal oscillation (A -> B -> A): true flicker signature vs monotonic motion
    for t in range(2, n):
        b0, b1, b2 = raw[t - 2], raw[t - 1], raw[t]
        for i in range(total_px):
            d1 = b1[i] - b0[i]
            d2 = b2[i] - b1[i]
            if (d1 >= osc_threshold and d2 <= -osc_threshold) or (d1 <= -osc_threshold and d2 >= osc_threshold):
                osc_counts[i] += 1

    max_possible_osc = max(1, n - 2)
    flicker_px = sum(1 for c in osc_counts if c >= max(1, max_possible_osc // 4))
    osc_img_bytes = bytes(min(255, int((c / max_possible_osc) * 255)) for c in osc_counts)
    osc_gray = Image.frombytes("L", (w, h), osc_img_bytes)

    metrics = {
        "frame_count": n,
        "mean_step_delta": round(sum(step_means) / max(1, len(step_means)), 3),
        "max_step_delta": round(max(step_means) if step_means else 0.0, 3),
        "flicker_pixel_fraction": round(flicker_px / max(1, total_px), 4),
        "flicker_detected": (flicker_px / max(1, total_px)) >= 0.004,
    }
    return metrics, _render_heatmap(osc_gray, gain=2.5)


def analyze_burst(
    burst_dir: Path | str,
    out_dir: Path | str | None = None,
    *,
    analysis_width: int = 240,
    osc_threshold: int = 12,
) -> dict[str, Any]:
    """Analyze a directory of consecutive stereo burst frames for flicker and stereo mismatch."""
    bdir = Path(burst_dir)
    files = sorted(list(bdir.glob("burst_*.bmp")) + list(bdir.glob("burst_*.png")))
    if len(files) < 3:
        raise ValueError(f"Need at least 3 burst_*.bmp/png frames in {bdir}, found {len(files)}")

    left_seq: list[Image.Image] = []
    right_seq: list[Image.Image] = []
    per_frame_stereo: list[float] = []

    for f in files:
        with Image.open(f) as im:
            l_img, r_img = split_sbs(im)
        ah = max(16, int(l_img.height * (analysis_width / l_img.width)))
        ls = l_img.resize((analysis_width, ah), Image.Resampling.BILINEAR)
        rs = r_img.resize((analysis_width, ah), Image.Resampling.BILINEAR)
        left_seq.append(ls)
        right_seq.append(rs)
        dx, err = _find_best_horizontal_shift(ls, rs, max_shift=16)
        per_frame_stereo.append(round(err, 2))

    left_metrics, left_heat = _analyze_eye_sequence(left_seq, osc_threshold=osc_threshold)
    right_metrics, right_heat = _analyze_eye_sequence(right_seq, osc_threshold=osc_threshold)

    stereo_min = min(per_frame_stereo)
    stereo_max = max(per_frame_stereo)
    result: dict[str, Any] = {
        "burst_dir": str(bdir),
        "frames_analyzed": len(files),
        "left_eye_flicker": left_metrics,
        "right_eye_flicker": right_metrics,
        "flicker_asymmetry": round(
            abs(left_metrics["flicker_pixel_fraction"] - right_metrics["flicker_pixel_fraction"]), 4
        ),
        "stereo_diff_per_frame": per_frame_stereo,
        "stereo_diff_mean": round(sum(per_frame_stereo) / len(per_frame_stereo), 2),
        "stereo_diff_swing": round(stereo_max - stereo_min, 2),
        "flicker_detected": bool(left_metrics["flicker_detected"] or right_metrics["flicker_detected"]),
    }

    target_dir = Path(out_dir) if out_dir is not None else bdir
    target_dir.mkdir(parents=True, exist_ok=True)

    # First frame stereo analysis too
    first_stereo = analyze_stereo_image(files[0], out_dir=target_dir)
    result["first_frame_stereo"] = first_stereo

    panel = Image.new("RGB", (left_heat.width * 2, left_heat.height))
    panel.paste(left_heat, (0, 0))
    panel.paste(right_heat, (left_heat.width, 0))
    heat_path = target_dir / "burst_flicker_heatmap.png"
    panel.save(heat_path)
    report_path = target_dir / "burst_flicker_report.json"
    result["flicker_heatmap"] = str(heat_path)
    result["report_json"] = str(report_path)
    report_path.write_text(json.dumps(result, indent=2, ensure_ascii=False), encoding="utf-8")
    return result
