"""Render the Veracia manuscript figures as vector PDFs."""

import json
from math import atan2, cos, sin
from pathlib import Path

from reportlab.lib.colors import HexColor, white
from reportlab.pdfgen.canvas import Canvas

PAPER = Path(__file__).resolve().parent
INK = HexColor("#172634")
ACCENT = HexColor("#23677D")
RULE = HexColor("#72838F")
PALE = HexColor("#E9F2F5")
GRID = HexColor("#D9E1E6")


def text(canvas, x, y, label, size=9, *, bold=False, align="left", color=INK):
    canvas.setFillColor(color)
    canvas.setFont("Helvetica-Bold" if bold else "Helvetica", size)
    writers = {"left": canvas.drawString, "center": canvas.drawCentredString, "right": canvas.drawRightString}
    writers[align](x, y, label)


def box(canvas, x, y, width, height, lines, *, emphasize=False):
    canvas.setStrokeColor(ACCENT if emphasize else RULE)
    canvas.setFillColor(PALE if emphasize else white)
    canvas.roundRect(x, y, width, height, 4, fill=1, stroke=1)
    first_baseline = y + height / 2 + (len(lines) - 1) * 5.5 - 3
    for index, line in enumerate(lines):
        text(canvas, x + width / 2, first_baseline - index * 11, line, bold=index == 0, align="center")


def arrow(canvas, start, end):
    canvas.setStrokeColor(RULE)
    canvas.setLineWidth(0.9)
    canvas.line(*start, *end)
    angle = atan2(end[1] - start[1], end[0] - start[0])
    for offset in (-0.53, 0.53):
        canvas.line(*end, end[0] - 5 * cos(angle + offset), end[1] - 5 * sin(angle + offset))


def pipeline(path):
    canvas = Canvas(str(path), pagesize=(490, 65), invariant=1)
    stages = [
        ("Parallel datasets", "13,048 items, 9 languages"),
        ("Benchmark all models", "Four Qwen3 sizes"),
        ("Replay routing offline", "Five source-grouped folds"),
        ("Compare policies", "Accuracy and call time"),
    ]
    for index, lines in enumerate(stages):
        x = 3 + index * 124
        box(canvas, x, 15, 111, 38, lines, emphasize=index == 2)
        if index < len(stages) - 1:
            arrow(canvas, (x + 111, 34), (x + 123, 34))
    canvas.save()


def decision(path):
    canvas = Canvas(str(path), pagesize=(238, 130), invariant=1)
    box(canvas, 17, 98, 204, 25, ("Request features and embedding",))
    arrow(canvas, (119, 98), (119, 88))
    box(canvas, 17, 63, 204, 25, ("Predict correctness for each smaller model",))
    arrow(canvas, (119, 63), (119, 53))
    box(canvas, 17, 30, 204, 23, ("Any score at or above threshold?",), emphasize=True)
    arrow(canvas, (76, 30), (76, 20))
    arrow(canvas, (166, 30), (166, 20))
    text(canvas, 2, 6, "Yes: cheapest passing model", 8.5, bold=True)
    text(canvas, 139, 6, "No: Qwen3-14B", 8.5, bold=True)
    canvas.save()


def policy_diffs(path, supplementary_json):
    """Each policy minus 14B alone, with 95% bootstrap intervals (from supplementary.py)."""
    diffs = json.loads(supplementary_json.read_text(encoding="utf-8"))["vs_14b"]
    rows = [("Predictive router", "predictive"), ("Language-by-task rule", "heuristic"),
            ("Matched random", "random_matched")]
    panels = [  # heading, value key, interval key, axis min, axis max, ticks, dashed reference
        ("Accuracy (points)", "accuracy_pp", "ci_pp", -2.5, 0.5, [-2, -1, 0], -2),
        ("Time (ms)", "time_ms", "ci_ms", -60, 10, [-60, -40, -20, 0], None),
    ]
    canvas = Canvas(str(path), pagesize=(238, 92), invariant=1)
    y_positions = [62, 46, 30]
    for (heading, key, ci_key, low, high, ticks, reference), x0 in zip(panels, (84, 163)):
        def sx(v, x0=x0, low=low, high=high):
            return x0 + 68 * (v - low) / (high - low)
        text(canvas, x0, 80, heading, 7.5, bold=True)
        canvas.setLineWidth(0.5)
        for tick in ticks:
            canvas.setStrokeColor(RULE if tick == 0 else GRID)
            canvas.line(sx(tick), 22, sx(tick), 72)
            text(canvas, sx(tick), 13, f"{tick:g}", 6.5, align="center", color=RULE)
        if reference is not None:
            canvas.setStrokeColor(RULE)
            canvas.setDash(2, 2)
            canvas.line(sx(reference), 22, sx(reference), 72)
            canvas.setDash()
        for y, (label, policy) in zip(y_positions, rows):
            if x0 == 84:
                text(canvas, 0, y - 2.5, label, 7.5)
            colour = ACCENT if policy == "predictive" else INK
            lo, hi = diffs[policy][ci_key]
            canvas.setStrokeColor(colour)
            canvas.setFillColor(colour)
            canvas.setLineWidth(1)
            canvas.line(sx(lo), y, sx(hi), y)
            canvas.circle(sx(diffs[policy][key]), y, 2, fill=1, stroke=0)
    canvas.save()


def main():
    figures = PAPER / "figures"
    figures.mkdir(exist_ok=True)
    pipeline(figures / "benchmark-pipeline.pdf")
    decision(figures / "router-decision.pdf")
    policy_diffs(figures / "policy-comparison.pdf", PAPER.parent / "results/processed/supplementary.json")


if __name__ == "__main__":
    main()
