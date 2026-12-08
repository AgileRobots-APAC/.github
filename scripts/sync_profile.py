#!/usr/bin/env python3
"""Maintain the repository table of the org profile README.

  sync_profile.py build   regenerate the table in both READMEs from profile/repos.yml
  sync_profile.py sync    add new public org repos to repos.yml ("other" group) and drop
                     rows whose repo/branch was deleted, made private or archived, then build

`sync` needs network access; set GITHUB_TOKEN to avoid API rate limits.
"""
import json
import os
import re
import sys
import urllib.error
import urllib.request
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "profile" / "repos.yml"
TARGETS = {"en": ROOT / "profile" / "README.md", "zh": ROOT / "profile" / "README.zh-CN.md"}
START, END = "<!-- repos:start -->", "<!-- repos:end -->"


def load():
    data = yaml.safe_load(DATA.read_text(encoding="utf-8"))
    for c in data["categories"]:
        c["repos"] = c["repos"] or []
    return data


def badge(entry, styles):
    s = {**styles[entry["style"]], **{k: entry[k] for k in ("message", "color", "logo", "logo_color") if k in entry}}
    label = entry["repo"].replace("_", "__")
    message = s["message"].replace("+", "%2B").replace(" ", "%20")
    url = f"https://img.shields.io/badge/{label}-{message}-{s['color']}?style=flat-square&logo={s['logo']}"
    if "logo_color" in s:
        url += f"&logoColor={s['logo_color']}"
    return url


def render(data, lang):
    org, styles = data["org"], data["styles"]
    rows, first = [], True
    for cat in data["categories"]:
        entries = cat["repos"]
        for i, e in enumerate(entries):
            lines = ["  <tr>"]
            name = cat["name_" + lang]
            if not name:  # uncategorized repos: one row each, labelled with the repo name
                lines.append(f'    <td width="120" align="center" valign="middle"><b>{e["repo"]}</b></td>')
            elif i == 0:
                span = f' rowspan="{len(entries)}"' if len(entries) > 1 else ""
                lines.append(f'    <td{span} width="120" align="center" valign="middle"><b>{name}</b></td>')
            width = ' width="300"' if first else ""
            first = False
            href = f"https://github.com/{org}/{e['repo']}{e.get('path', '')}"
            alt = e.get("alt", e["repo"])
            lines += [
                f"    <td{width}>",
                f'      <a href="{href}"><img src="{badge(e, styles)}" alt="{alt}"></a>',
                "    </td>",
                f"    <td>{e['desc_' + lang]}</td>",
                "  </tr>",
            ]
            rows.append("\n".join(lines))
    return '<table width="100%">\n' + "\n".join(rows) + "\n</table>"


def build():
    data = load()
    for lang, path in TARGETS.items():
        text = path.read_text(encoding="utf-8")
        pat = re.compile(re.escape(START) + r".*?" + re.escape(END), re.S)
        if not pat.search(text):
            sys.exit(f"{path}: missing {START} / {END} markers")
        new = f"{START}\n{render(data, lang)}\n{END}"
        path.write_text(pat.sub(lambda _: new, text), encoding="utf-8")


def api(url):
    req = urllib.request.Request(url, headers={"Accept": "application/vnd.github+json"})
    if os.environ.get("GITHUB_TOKEN"):
        req.add_header("Authorization", f"Bearer {os.environ['GITHUB_TOKEN']}")
    with urllib.request.urlopen(req) as r:
        return json.load(r)


def sync():
    data = load()
    known = {e["repo"] for c in data["categories"] for e in c["repos"]} | set(data.get("ignore", []))
    page, found = 1, []
    while True:
        batch = api(f"https://api.github.com/orgs/{data['org']}/repos?type=public&per_page=100&page={page}")
        found += batch
        if len(batch) < 100:
            break
        page += 1
    if not found:
        sys.exit("API returned no public repos; refusing to touch repos.yml")
    live = {r["name"] for r in found if not r.get("archived") and not r.get("private")}

    def gone(repo, path):
        """Entry is stale if its repo is gone, or (for /tree/<branch> rows) its branch is."""
        if repo not in live:
            return True
        if path.startswith("/tree/"):
            try:
                api(f"https://api.github.com/repos/{data['org']}/{repo}/branches/{path[len('/tree/'):]}")
            except urllib.error.HTTPError as e:
                if e.code == 404:
                    return True
                raise
        return False

    text = DATA.read_text(encoding="utf-8")
    block_re = re.compile(r"^      - repo: (\S+)\n(?:        .*\n)*", re.M)

    def drop(m):
        path = re.search(r"^        path: (\S+)$", m.group(0), re.M)
        path = path.group(1) if path else ""
        if gone(m.group(1), path):
            print(f"removed: {m.group(1)}{path}")
            return ""
        return m.group(0)

    stripped = block_re.sub(drop, text)  # each row is judged on its own (Humble and Jazzy are separate)
    if stripped != text:
        DATA.write_text(stripped, encoding="utf-8")
        data = load()
    new = [r for r in found if r["name"] not in known and not r.get("archived") and not r.get("private")]
    other = next((c for c in data["categories"] if c["id"] == "other"), None)
    if other is None:
        sys.exit('repos.yml has no category with id "other"; add it back (see git history)')
    entries = []
    for r in sorted(new, key=lambda r: r["name"]):
        desc = (r.get("description") or r["name"]).replace("&", "&amp;").replace("<", "&lt;")
        entries.append({"repo": r["name"], "style": "repo", "desc_en": desc, "desc_zh": desc})
        print(f"new public repo: {r['name']}")
    if entries:
        # Append textually so comments/formatting in repos.yml are preserved.
        text = DATA.read_text(encoding="utf-8")
        block = "".join(
            f"      - repo: {e['repo']}\n        style: repo\n"
            f"        desc_en: {json.dumps(e['desc_en'], ensure_ascii=False)}\n"
            f"        desc_zh: {json.dumps(e['desc_zh'], ensure_ascii=False)}\n"
            for e in entries
        )
        if other["repos"]:
            text = text.rstrip("\n") + "\n" + block
        else:
            text = re.sub(r"    repos:(?: \[\])?\s*$", "    repos:\n" + block.rstrip("\n"), text.rstrip("\n")) + "\n"
        DATA.write_text(text, encoding="utf-8")
    build()


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else ""
    {"build": build, "sync": sync}.get(cmd, lambda: sys.exit(__doc__))()
