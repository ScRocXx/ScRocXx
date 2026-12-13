#!/usr/bin/env python3
"""Generate a self-hosted monochrome GitHub stats SVG from live public GitHub data."""

from __future__ import annotations

import argparse
import datetime
import json
import os
import re
import urllib.parse
import urllib.request


def gh_get_json(url: str, token: str | None = None) -> object:
    headers = {"User-Agent": "Mozilla/5.0", "Accept": "application/vnd.github+json"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    req = urllib.request.Request(url, headers=headers)
    with urllib.request.urlopen(req, timeout=20) as resp:
        return json.loads(resp.read().decode("utf-8"))


def gh_graphql(query: str, variables: dict[str, object], token: str) -> dict[str, object]:
    body = json.dumps({"query": query, "variables": variables}).encode("utf-8")
    req = urllib.request.Request(
        "https://api.github.com/graphql",
        data=body,
        headers={
            "User-Agent": "Mozilla/5.0",
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json",
        },
    )
    with urllib.request.urlopen(req, timeout=20) as resp:
        return json.loads(resp.read().decode("utf-8"))


def fetch_daily_public_contributions(username: str, start_year: int, end_year: int) -> tuple[dict[str, int], int]:
    daily: dict[str, int] = {}
    for year in range(start_year, end_year + 1):
        url = f"https://github.com/users/{username}/contributions?from={year}-01-01&to={year}-12-31"
        html = urllib.request.urlopen(
            urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"}),
            timeout=20,
        ).read().decode("utf-8")
        id_to_date: dict[str, str] = {}
        for td in re.findall(r"<td\b[^>]*>", html):
            md = re.search(r'data-date="(\d{4}-\d{2}-\d{2})"', td)
            mi = re.search(r'id="(contribution-day-component-\d+-\d+)"', td)
            if md and mi:
                id_to_date[mi.group(1)] = md.group(1)
        for attrs, tip in re.findall(r"<tool-tip\b([^>]*)>([^<]+)</tool-tip>", html):
            mf = re.search(r'for="(contribution-day-component-\d+-\d+)"', attrs)
            if not mf:
                continue
            d = id_to_date.get(mf.group(1))
            if not d:
                continue
            mn = re.match(r"(\d+)\s+contributions?", tip.strip())
            daily[d] = int(mn.group(1)) if mn else 0

    # Also grab rolling 12-month header directly from GitHub
    last12_html = urllib.request.urlopen(
        urllib.request.Request(
            f"https://github.com/users/{username}/contributions",
            headers={"User-Agent": "Mozilla/5.0"},
        ),
        timeout=20,
    ).read().decode("utf-8")
    m12 = re.search(r"(\d[\d,]*)\s+contributions?\s+in\s+the\s+last\s+year", last12_html, re.I)
    last_12m = int(m12.group(1).replace(",", "")) if m12 else 0
    return daily, last_12m


def fmt_date(d: str) -> str:
    dt = datetime.date.fromisoformat(d)
    return dt.strftime("%b ") + str(dt.day)


def fmt_full(d: str) -> str:
    dt = datetime.date.fromisoformat(d)
    return dt.strftime("%b ") + str(dt.day) + f", {dt.year}"


def compute_streaks(daily: dict[str, int], created_date: str, today_date: str) -> tuple[int, str, int, str]:
    dates = sorted(d for d in daily if created_date <= d <= today_date)
    longest = 0
    ls = le = ""
    run = 0
    rs = ""
    for d in dates:
        if daily[d] > 0:
            if run == 0:
                rs = d
            run += 1
            if run > longest:
                longest = run
                ls, le = rs, d
        else:
            run = 0

    idx = len(dates) - 1
    if idx >= 0 and daily[dates[idx]] == 0:
        idx -= 1
    cur = 0
    ce = dates[idx] if idx >= 0 else today_date
    cs = ce
    while idx >= 0 and daily[dates[idx]] > 0:
        cur += 1
        cs = dates[idx]
        idx -= 1

    cur_range = f"{fmt_date(cs)} - {fmt_date(ce)}" if cur > 0 else "No active streak"
    long_range = f"{fmt_date(ls)} - {fmt_date(le)}" if longest > 0 else "-"
    return cur, cur_range, longest, long_range


def fetch_activity_and_languages(username: str, token: str | None) -> dict[str, object]:
    user_info = gh_get_json(f"https://api.github.com/users/{username}", token)
    created_date = str(user_info["created_at"])[:10]

    repos = gh_get_json(f"https://api.github.com/users/{username}/repos?per_page=100&type=owner", token)
    non_fork_repos = [r for r in repos if not r.get("fork")]
    stars = sum(int(r.get("stargazers_count", 0)) for r in repos)

    prs = 0
    issues = 0
    commits_12m = 0
    lang_bytes: dict[str, int] = {}

    if token:
        q = """
        query($login: String!) {
          user(login: $login) {
            contributionsCollection {
              totalCommitContributions
              totalPullRequestContributions
              totalIssueContributions
            }
            pullRequests { totalCount }
            issues { totalCount }
            repositories(first: 100, ownerAffiliations: OWNER, isFork: false, privacy: PUBLIC) {
              nodes {
                languages(first: 15, orderBy: {field: SIZE, direction: DESC}) {
                  edges {
                    size
                    node { name }
                  }
                }
              }
            }
          }
        }
        """
        try:
            gql = gh_graphql(q, {"login": username}, token)
            u = gql["data"]["user"]  # type: ignore[index]
            cc = u["contributionsCollection"]
            commits_12m = int(cc["totalCommitContributions"])
            prs = int(u["pullRequests"]["totalCount"])
            issues = int(u["issues"]["totalCount"])
            for repo in u["repositories"]["nodes"]:
                for edge in repo["languages"]["edges"]:
                    name = edge["node"]["name"]
                    lang_bytes[name] = lang_bytes.get(name, 0) + int(edge["size"])
        except Exception:
            pass

    if not lang_bytes:
        for r in non_fork_repos:
            langs = gh_get_json(r["languages_url"], token)
            for k, v in langs.items():  # type: ignore[union-attr]
                lang_bytes[k] = lang_bytes.get(k, 0) + int(v)

    if prs == 0:
        pr_res = gh_get_json(
            "https://api.github.com/search/issues?q=" + urllib.parse.quote(f"author:{username} type:pr is:public"),
            token,
        )
        prs = int(pr_res.get("total_count", 0))  # type: ignore[union-attr]
    if issues == 0:
        is_res = gh_get_json(
            "https://api.github.com/search/issues?q=" + urllib.parse.quote(f"author:{username} type:issue is:public"),
            token,
        )
        issues = int(is_res.get("total_count", 0))  # type: ignore[union-attr]

    return {
        "created_date": created_date,
        "public_repos": len(non_fork_repos),
        "stars": stars,
        "prs": prs,
        "issues": issues,
        "commits_12m": commits_12m,
        "lang_bytes": lang_bytes,
    }


def esc(s: str) -> str:
    return s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace('"', "&quot;")


def render_stats_svg(
    username: str,
    total_contrib: int,
    last_12m: int,
    created_date: str,
    cur_streak: int,
    cur_range: str,
    longest_streak: int,
    long_range: str,
    activity: dict[str, object],
) -> str:
    lang_bytes: dict[str, int] = activity["lang_bytes"]  # type: ignore[assignment]
    sorted_langs = sorted(lang_bytes.items(), key=lambda kv: -kv[1])
    total_bytes = sum(v for _, v in sorted_langs) or 1
    top4 = sorted_langs[:4]
    other_bytes = sum(v for _, v in sorted_langs[4:])
    segments = list(top4)
    if other_bytes > 0:
        segments.append(("Other", other_bytes))

    bar_colors = ["#e9e7e1", "#bdbbb4", "#8b8a86", "#5c5b57", "#32312e"]
    bar_x = 34.0
    bar_w = 832.0
    bar_y = 186
    bar_h = 8

    bar_rects = []
    cur_x = bar_x
    for idx, (name, val) in enumerate(segments):
        seg_w = max(4.0, (val / total_bytes) * bar_w)
        if idx == len(segments) - 1:
            seg_w = max(0.0, (bar_x + bar_w) - cur_x)
        col = bar_colors[min(idx, len(bar_colors) - 1)]
        bar_rects.append(
            f'<rect x="{cur_x:.1f}" y="{bar_y}" width="{seg_w:.1f}" height="{bar_h}" fill="{col}"/>'
        )
        cur_x += seg_w

    legend_items = []
    lx = 34
    for idx, (name, val) in enumerate(segments):
        pct = (val / total_bytes) * 100
        col = bar_colors[min(idx, len(bar_colors) - 1)]
        label = f"{esc(name)} {pct:.1f}%"
        legend_items.append(
            f'<circle cx="{lx + 4}" cy="212" r="4" fill="{col}"/>'
            f'<text x="{lx + 14}" y="216" font-family="\'Courier New\',monospace" font-size="11" fill="#8b8a86">{label}</text>'
        )
        lx += len(label) * 7 + 34

    commits_12m = int(activity["commits_12m"])  # type: ignore[arg-type]
    commits_pill = f"COMMITS (12M): {commits_12m}" if commits_12m > 0 else f"LAST 12M: {last_12m}"
    summary = (
        f"PUBLIC REPOS: {activity['public_repos']}   ·   "
        f"{commits_pill}   ·   "
        f"PULL REQUESTS: {activity['prs']}   ·   "
        f"ISSUES: {activity['issues']}   ·   "
        f"STARS: {activity['stars']}"
    )

    since_str = f"{fmt_full(created_date)} - Present"

    return f'''<svg width="900" height="236" viewBox="0 0 900 236" xmlns="http://www.w3.org/2000/svg">
  <defs>
    <clipPath id="stclip">
      <rect width="900" height="236" rx="12"/>
    </clipPath>
    <clipPath id="barclip">
      <rect x="34" y="{bar_y}" width="832" height="{bar_h}" rx="4"/>
    </clipPath>
  </defs>

  <g clip-path="url(#stclip)">
    <rect width="900" height="236" fill="#000000"/>
    <rect x="1.5" y="1.5" width="897" height="233" rx="11" fill="none" stroke="#262626" stroke-width="1.5"/>

    <!-- Top Header -->
    <text x="34" y="30" font-family="'Courier New',monospace" font-size="11" font-weight="700" fill="#8b8a86" letter-spacing="2">
      PUBLIC GITHUB TELEMETRY // @{esc(username.upper())}
    </text>
    <text x="866" y="30" text-anchor="end" font-family="'Courier New',monospace" font-size="11" fill="#8b8a86" letter-spacing="1.4">
      12M PUBLIC: {last_12m}
    </text>
    <line x1="34" y1="42" x2="866" y2="42" stroke="#262626" stroke-width="1"/>

    <!-- Column Dividers -->
    <line x1="300" y1="54" x2="300" y2="140" stroke="#262626" stroke-width="1"/>
    <line x1="600" y1="54" x2="600" y2="140" stroke="#262626" stroke-width="1"/>

    <!-- Col 1: Total Public Contributions -->
    <text x="150" y="96" text-anchor="middle" font-family="Impact,'Arial Narrow','Segoe UI',sans-serif" font-size="44" font-weight="900" fill="#e9e7e1" letter-spacing="1">
      {total_contrib}
    </text>
    <text x="150" y="116" text-anchor="middle" font-family="'Segoe UI',Arial,sans-serif" font-size="12" font-weight="600" fill="#e9e7e1">
      Public Contributions
    </text>
    <text x="150" y="134" text-anchor="middle" font-family="'Courier New',monospace" font-size="10.5" fill="#8b8a86">
      {esc(since_str)}
    </text>

    <!-- Col 2: Current Streak (with pulse ring) -->
    <circle cx="450" cy="83" r="30" fill="none" stroke="#262626" stroke-width="2"/>
    <circle cx="450" cy="83" r="30" fill="none" stroke="#e9e7e1" stroke-width="1.8" stroke-dasharray="140 50">
      <animateTransform attributeName="transform" type="rotate" from="0 450 83" to="360 450 83" dur="14s" repeatCount="indefinite"/>
    </circle>
    <text x="450" y="95" text-anchor="middle" font-family="Impact,'Arial Narrow','Segoe UI',sans-serif" font-size="34" font-weight="900" fill="#e9e7e1">
      {cur_streak}
    </text>
    <text x="450" y="128" text-anchor="middle" font-family="'Segoe UI',Arial,sans-serif" font-size="12" font-weight="600" fill="#e9e7e1">
      Current Streak
    </text>
    <text x="450" y="143" text-anchor="middle" font-family="'Courier New',monospace" font-size="10.5" fill="#8b8a86">
      {esc(cur_range)}
    </text>

    <!-- Col 3: Longest Streak -->
    <text x="750" y="96" text-anchor="middle" font-family="Impact,'Arial Narrow','Segoe UI',sans-serif" font-size="44" font-weight="900" fill="#e9e7e1" letter-spacing="1">
      {longest_streak}
    </text>
    <text x="750" y="116" text-anchor="middle" font-family="'Segoe UI',Arial,sans-serif" font-size="12" font-weight="600" fill="#e9e7e1">
      Longest Streak
    </text>
    <text x="750" y="134" text-anchor="middle" font-family="'Courier New',monospace" font-size="10.5" fill="#8b8a86">
      {esc(long_range)}
    </text>

    <!-- Activity Summary Bar -->
    <line x1="34" y1="154" x2="866" y2="154" stroke="#262626" stroke-width="1"/>
    <text x="450" y="174" text-anchor="middle" font-family="'Courier New',monospace" font-size="11" fill="#8b8a86" letter-spacing="0.8">
      {esc(summary)}
    </text>

    <!-- Byte-Weighted Monochrome Languages -->
    <g clip-path="url(#barclip)">
      {"".join(bar_rects)}
    </g>
    {"".join(legend_items)}
  </g>
</svg>'''


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--user", default="ScRocXx")
    parser.add_argument("--out-dir", default="dist")
    args = parser.parse_args()

    token = os.environ.get("GITHUB_TOKEN") or None
    activity = fetch_activity_and_languages(args.user, token)
    created_date = str(activity["created_date"])
    today_date = datetime.datetime.now(datetime.timezone.utc).date().isoformat()
    start_year = int(created_date[:4])
    end_year = int(today_date[:4])

    daily, last_12m = fetch_daily_public_contributions(args.user, start_year, end_year)
    total_contrib = sum(v for d, v in daily.items() if created_date <= d <= today_date)
    cur_streak, cur_range, longest_streak, long_range = compute_streaks(daily, created_date, today_date)

    svg = render_stats_svg(
        args.user,
        total_contrib,
        last_12m,
        created_date,
        cur_streak,
        cur_range,
        longest_streak,
        long_range,
        activity,
    )
    os.makedirs(args.out_dir, exist_ok=True)
    out_path = os.path.join(args.out_dir, "github-stats.svg")
    with open(out_path, "w", encoding="utf-8", newline="\n") as f:
        f.write(svg)
    print(f"Wrote {out_path} ({len(svg)} bytes, total={total_contrib}, last12m={last_12m}, streak={cur_streak}/{longest_streak})")


if __name__ == "__main__":
    main()
