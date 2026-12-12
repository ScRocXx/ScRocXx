#!/usr/bin/env python3
"""Generate monochrome contribution-grid snake SVGs strictly bounded to rows 0..6."""

from __future__ import annotations

import argparse
from collections import deque
import os
import re
import urllib.request


COLS = 53
ROWS = 7
CELL = 12
PITCH = 16
PAD = 4
SNAKE_LEN = 5
STEP_MS = 110


def fetch_grid(username: str) -> list[list[int]]:
    url = f"https://github.com/users/{username}/contributions"
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(req, timeout=20) as resp:
        html = resp.read().decode("utf-8")

    grid = [[0] * COLS for _ in range(ROWS)]
    row_blocks = re.findall(r"<tr[^>]*>(.*?)</tr>", html, re.S)
    r_idx = 0
    for block in row_blocks:
        tds = re.findall(
            r'data-ix="(\d+)"[^>]*data-date="\d{4}-\d{2}-\d{2}"[^>]*data-level="(\d)"',
            block,
        )
        if not tds:
            continue
        if r_idx < ROWS:
            for col_s, lvl_s in tds:
                c = int(col_s)
                if 0 <= c < COLS:
                    grid[r_idx][c] = int(lvl_s)
            r_idx += 1
    return grid


def bfs_path(start: tuple[int, int], goal: tuple[int, int], max_col: int) -> list[tuple[int, int]]:
    q = deque([start])
    parent: dict[tuple[int, int], tuple[int, int] | None] = {start: None}
    while q:
        r, c = q.popleft()
        if (r, c) == goal:
            break
        # Prefer moving smoothly horizontally/vertically inside [0..ROWS-1] x [0..max_col]
        for dr, dc in ((0, 1), (1, 0), (0, -1), (-1, 0)):
            nr, nc = r + dr, c + dc
            if 0 <= nr < ROWS and 0 <= nc <= max_col and (nr, nc) not in parent:
                parent[(nr, nc)] = (r, c)
                q.append((nr, nc))
    path = []
    cur: tuple[int, int] | None = goal
    while cur is not None and cur != start:
        path.append(cur)
        cur = parent[cur]
    path.reverse()
    return path


def build_snake_path(grid: list[list[int]]) -> tuple[list[tuple[int, int]], dict[tuple[int, int], int]]:
    targets = [(r, c) for c in range(COLS) for r in range(ROWS) if grid[r][c] > 0]
    if not targets:
        # Fallback clean sweep across row 3 if profile has zero contributions
        path = [(3, c) for c in range(COLS)]
        return path, {}

    max_col = max(c for _, c in targets)
    cur = targets[0]
    remaining = set(targets)
    remaining.discard(cur)
    path: list[tuple[int, int]] = [cur]
    eaten_step: dict[tuple[int, int], int] = {cur: 0}

    while remaining:
        # Pick nearest target (preferring lower distance, slight left-to-right tie-break)
        nxt = min(remaining, key=lambda p: (abs(p[0] - cur[0]) + abs(p[1] - cur[1]), p[1], p[0]))
        seg = bfs_path(cur, nxt, max(max_col, COLS - 1))
        for step_pos in seg:
            path.append(step_pos)
            idx = len(path) - 1
            if step_pos in remaining:
                remaining.discard(step_pos)
                eaten_step[step_pos] = idx
        cur = nxt

    # Return cleanly back to start inside the grid so the loop is seamless
    if cur != path[0]:
        back = bfs_path(cur, path[0], max(max_col, COLS - 1))
        path.extend(back[:-1])

    # Verify strict bounds: never row < 0 or row >= ROWS
    for r, c in path:
        assert 0 <= r < ROWS and 0 <= c < COLS, f"Out-of-bounds snake step: {(r, c)}"

    return path, eaten_step


def render_svg(
    grid: list[list[int]],
    path: list[tuple[int, int]],
    eaten_step: dict[tuple[int, int], int],
    palette: dict[str, object],
) -> str:
    w = COLS * PITCH - (PITCH - CELL) + PAD * 2
    h = ROWS * PITCH - (PITCH - CELL) + PAD * 2
    total_steps = max(len(path), 1)
    dur_ms = total_steps * STEP_MS

    levels: list[str] = palette["levels"]  # type: ignore[assignment]
    snake_colors: list[str] = palette["snake"]  # type: ignore[assignment]
    border: str = palette["border"]  # type: ignore[assignment]

    css = [
        f":root{{--ce:{levels[0]};--c1:{levels[1]};--c2:{levels[2]};--c3:{levels[3]};--c4:{levels[4]};--bd:{border}}}",
        f".c{{shape-rendering:geometricPrecision;stroke:var(--bd);stroke-width:1px;width:{CELL}px;height:{CELL}px}}",
    ]

    # Cell animations when eaten
    rects = []
    for c in range(COLS):
        for r in range(ROWS):
            x = PAD + c * PITCH
            y = PAD + r * PITCH
            lvl = grid[r][c]
            cls = f"c l{lvl}"
            if (r, c) in eaten_step and lvl > 0:
                s = eaten_step[(r, c)]
                p_eat = (s / total_steps) * 100
                kname = f"k_{r}_{c}"
                col_var = f"var(--c{lvl})"
                if p_eat < 0.2:
                    css.append(
                        f"@keyframes {kname}{{0%,35%{{fill:var(--ce)}}40%,100%{{fill:{col_var}}}}}"
                    )
                else:
                    p_after = min(98.5, p_eat + 0.2)
                    p_hold = min(99.2, max(p_after + 0.2, p_eat + 35.0))
                    p_done = min(99.8, p_hold + 1.5)
                    css.append(
                        f"@keyframes {kname}{{0%,{p_eat:.2f}%{{fill:{col_var}}}{p_after:.2f}%,{p_hold:.2f}%{{fill:var(--ce)}}{p_done:.2f}%,100%{{fill:{col_var}}}}}"
                    )
                cls += f" {kname}"
                css.append(f".{kname}{{animation:{kname} {dur_ms}ms linear infinite}}")
            rects.append(f'<rect class="{cls}" x="{x}" y="{y}" rx="2.5" ry="2.5"/>')

    for lvl in range(5):
        var = "ce" if lvl == 0 else f"c{lvl}"
        css.append(f".l{lvl}{{fill:var(--{var})}}")

    # Snake segment keyframes (strictly clamped to grid cells)
    snake_rects = []
    for seg_idx in range(SNAKE_LEN):
        kf_lines = []
        # Sample keyframes at each step (compressed when consecutive directions repeat? No, discrete steps look crisp)
        for step_i in range(total_steps):
            pr, pc = path[(step_i - seg_idx) % total_steps]
            px = PAD + pc * PITCH
            py = PAD + pr * PITCH
            pct = (step_i / total_steps) * 100
            kf_lines.append(f"{pct:.2f}%{{transform:translate({px}px,{py}px)}}")
        pr0, pc0 = path[(total_steps - seg_idx) % total_steps]
        px0 = PAD + pc0 * PITCH
        py0 = PAD + pr0 * PITCH
        kf_lines.append(f"100%{{transform:translate({px0}px,{py0}px)}}")
        sname = f"sn{seg_idx}"
        css.append(f"@keyframes {sname}{{{''.join(kf_lines)}}}")

        pad_inset = 0 if seg_idx == 0 else min(seg_idx * 0.6, 2.2)
        size = CELL - pad_inset * 2
        rx = 3.5 if seg_idx == 0 else 2.5
        scolor = snake_colors[min(seg_idx, len(snake_colors) - 1)]
        css.append(
            f".{sname}{{fill:{scolor};animation:{sname} {dur_ms}ms linear infinite}}"
        )
        snake_rects.append(
            f'<rect class="{sname}" x="{pad_inset:.1f}" y="{pad_inset:.1f}" width="{size:.1f}" height="{size:.1f}" rx="{rx}"/>'
        )

    return (
        f'<svg viewBox="0 0 {w} {h}" width="{w}" height="{h}" xmlns="http://www.w3.org/2000/svg">'
        f'<style>{"".join(css)}</style>'
        f'{"".join(rects)}'
        f'{"".join(reversed(snake_rects))}'
        f"</svg>"
    )


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--user", default="ScRocXx")
    parser.add_argument("--out-dir", default="dist")
    args = parser.parse_args()

    grid = fetch_grid(args.user)
    path, eaten_step = build_snake_path(grid)
    os.makedirs(args.out_dir, exist_ok=True)

    palettes = {
        "github-contribution-grid-snake-dark.svg": {
            "levels": ["#161615", "#2a2927", "#454440", "#66655f", "#8b8a86"],
            "border": "#0a0a0a",
            "snake": ["#ffffff", "#e9e7e1", "#cfcdc6", "#a8a7a2", "#7a7974"],
        },
        "github-contribution-grid-snake.svg": {
            "levels": ["#ebedf0", "#d4d8dd", "#b8bfc7", "#949ca6", "#727a84"],
            "border": "#ffffff",
            "snake": ["#000000", "#1a1a1a", "#333333", "#4d4d4d", "#666666"],
        },
    }

    for fname, pal in palettes.items():
        svg = render_svg(grid, path, eaten_step, pal)
        out_path = os.path.join(args.out_dir, fname)
        with open(out_path, "w", encoding="utf-8", newline="\n") as f:
            f.write(svg)
        print(f"Wrote {out_path} ({len(svg)} bytes, steps={len(path)}, eaten={len(eaten_step)})")


if __name__ == "__main__":
    main()
