"""Render the Veracia manuscript figures as vector PDFs."""

import csv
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
    box(canvas, 17, 63, 204, 25, ("Predict correctness for each model",))
    arrow(canvas, (119, 63), (119, 53))
    box(canvas, 17, 30, 204, 23, ("Any score at or above threshold?",), emphasize=True)
    arrow(canvas, (76, 30), (76, 20))
    arrow(canvas, (166, 30), (166, 20))
    text(canvas, 2, 6, "Yes: cheapest passing model", 8.5, bold=True)
    text(canvas, 139, 6, "No: Qwen3-14B", 8.5, bold=True)
    canvas.save()


def policy_bars(path, policy_csv):
    with policy_csv.open(newline="", encoding="utf-8") as handle:
        policies = {row["policy"]: row for row in csv.DictReader(handle)}
    rows = [
        ("14B only", "single_3"),
        ("Learned router", "predictive"),
        ("Task/lang. rule", "heuristic"),
        ("Confidence cascade", "cascade"),
        ("Matched random", "random_matched"),
    ]
    canvas = Canvas(str(path), pagesize=(238, 121), invariant=1)
    y_positions = [87, 70, 53, 36, 19]
    panels = [
        ("Accuracy (%)", "accuracy", 1.0, 80, 56, True),
        ("Mean call time (ms)", "mean_cost_s", 1.0, 160, 54, False),
    ]
    for heading, key, maximum, start, width, accuracy in panels:
        text(canvas, start, 109, heading, 8.5, bold=True)
        for y, (label, policy) in zip(y_positions, rows):
            if accuracy:
                text(canvas, 0, y - 2.8, label, 8.1)
            value = float(policies[policy][key])
            canvas.setFillColor(GRID)
            canvas.rect(start, y - 3.5, width, 7, fill=1, stroke=0)
            canvas.setFillColor(ACCENT if policy == "predictive" else RULE)
            canvas.rect(start, y - 3.5, width * value / maximum, 7, fill=1, stroke=0)
            label_value = f"{value * 100:.2f}" if accuracy else f"{value * 1000:.1f}"
            text(canvas, start + width + 3, y - 2.8, label_value, 7.2)
        text(canvas, start, 4, "0", 7)
        text(canvas, start + width, 4, "100" if accuracy else "1,000", 7, align="right")
    canvas.save()


def main():
    figures = PAPER / "figures"
    figures.mkdir(exist_ok=True)
    pipeline(figures / "benchmark-pipeline.pdf")
    decision(figures / "router-decision.pdf")
    policy_bars(figures / "policy-comparison.pdf", PAPER.parent / "results/processed/policies.csv")


if __name__ == "__main__":
    main()
