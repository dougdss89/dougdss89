"""Gera os cards SVG do README de perfil (tema claro e escuro) a partir da API do GitHub.

Conta apenas dados públicos, para o resultado ser o mesmo no GitHub Actions e na sua máquina.
Uso: GITHUB_TOKEN=... GITHUB_USER=dougdss89 python3 scripts/gerar_cards.py
"""

import json
import os
import urllib.parse
import urllib.request
from datetime import date
from html import escape
from pathlib import Path

USER = os.environ.get("GITHUB_USER", "dougdss89")
TOKEN = os.environ["GITHUB_TOKEN"]
OUT = Path(__file__).resolve().parent.parent / "assets" / "cards"
# Notebooks guardam as saídas junto com o código, e isso infla o tamanho em bytes.
IGNORED_LANGUAGES = {"Jupyter Notebook"}
MAX_LANGUAGES = 6
MONTHS = "jan fev mar abr mai jun jul ago set out nov dez".split()
FONT = "font-family=\"'Segoe UI',Ubuntu,'Helvetica Neue',Arial,sans-serif\""
THEMES = {
    "dark": {"bg": "#0d1117", "border": "#30363d", "title": "#58a6ff", "text": "#e6edf3",
             "muted": "#8b949e", "accent": "#58a6ff", "track": "#21262d"},
    "light": {"bg": "#ffffff", "border": "#d0d7de", "title": "#0969da", "text": "#1f2328",
              "muted": "#59636e", "accent": "#0969da", "track": "#eaeef2"},
}  # fmt: skip

QUERY = """
query($login: String!) {
  user(login: $login) {
    id
    contributionsCollection {
      contributionCalendar {
        totalContributions
        weeks { contributionDays { date contributionCount } }
      }
    }
    repositories(first: 100, ownerAffiliations: OWNER, isFork: false, privacy: PUBLIC) {
      totalCount
      nodes { name languages(first: 20) { edges { size node { name color } } } }
    }
  }
}
"""

BRANCHES_QUERY = """
query($login: String!, $repo: String!, $cursor: String) {
  repository(owner: $login, name: $repo) {
    refs(refPrefix: "refs/heads/", first: 100, after: $cursor) {
      pageInfo { hasNextPage endCursor }
      nodes { name }
    }
  }
}
"""

COMMITS_QUERY = """
query($login: String!, $repo: String!, $ref: String!, $author: ID!, $cursor: String) {
  repository(owner: $login, name: $repo) {
    ref(qualifiedName: $ref) {
      target {
        ... on Commit {
          history(first: 100, after: $cursor, author: {id: $author}) {
            pageInfo { hasNextPage endCursor }
            nodes { authoredDate messageHeadline }
          }
        }
      }
    }
  }
}
"""


def call(url: str, body: dict | None = None) -> dict:
    request = urllib.request.Request(
        url,
        data=json.dumps(body).encode() if body else None,
        headers={"Authorization": f"Bearer {TOKEN}", "User-Agent": "profile-cards"},
    )
    with urllib.request.urlopen(request, timeout=30) as response:
        data = json.load(response)
    if data.get("errors"):
        raise RuntimeError(data["errors"])
    return data


def count(kind: str, query: str) -> int:
    params = urllib.parse.urlencode({"q": query, "per_page": 1})
    return call(f"https://api.github.com/search/{kind}?{params}")["total_count"]


def graphql(query: str, **variables: str | None) -> dict:
    body = {"query": query, "variables": variables}
    return call("https://api.github.com/graphql", body)["data"]


def branches(repo: str) -> list[str]:
    names, cursor = [], None
    while True:
        refs = graphql(BRANCHES_QUERY, login=USER, repo=repo, cursor=cursor)["repository"]["refs"]
        names += [node["name"] for node in refs["nodes"]]
        if not refs["pageInfo"]["hasNextPage"]:
            return names
        cursor = refs["pageInfo"]["endCursor"]


def commits_in_all_branches(repos: list[str], author: str) -> int:
    """Conta os commits do autor em todas as branches, uma vez cada.

    Cherry-pick e rebase mudam o SHA, mas preservam a data de autoria e o título. Por isso a
    chave é essa dupla, e não o SHA.
    """
    seen: set[tuple[str, str, str]] = set()
    for repo in repos:
        for branch in branches(repo):
            cursor = None
            while True:
                data = graphql(COMMITS_QUERY, login=USER, repo=repo, ref=f"refs/heads/{branch}",
                               author=author, cursor=cursor)  # fmt: skip
                ref = data["repository"]["ref"]
                if ref is None:  # branch apagada durante a execução
                    break
                history = ref["target"]["history"]
                seen |= {(repo, c["authoredDate"], c["messageHeadline"]) for c in history["nodes"]}
                if not history["pageInfo"]["hasNextPage"]:
                    break
                cursor = history["pageInfo"]["endCursor"]
    return len(seen)


def number(value: int) -> str:
    return f"{value:,}".replace(",", ".")


def longest_streak(days: list[dict]) -> int:
    best = current = 0
    for day in days:
        current = current + 1 if day["contributionCount"] else 0
        best = max(best, current)
    return best


def monthly_totals(days: list[dict]) -> list[tuple[str, int]]:
    totals: dict[str, int] = {}
    for day in days:
        totals[day["date"][:7]] = totals.get(day["date"][:7], 0) + day["contributionCount"]
    return [(MONTHS[int(key[5:]) - 1], total) for key, total in sorted(totals.items())[-12:]]


def languages(repos: list[dict]) -> list[tuple[str, str, float]]:
    sizes: dict[str, int] = {}
    colors: dict[str, str] = {}
    for repo in repos:
        for edge in repo["languages"]["edges"]:
            name = edge["node"]["name"]
            if name not in IGNORED_LANGUAGES:
                sizes[name] = sizes.get(name, 0) + edge["size"]
                colors[name] = edge["node"]["color"] or "#8b949e"
    total = sum(sizes.values()) or 1
    top = sorted(sizes.items(), key=lambda item: -item[1])[:MAX_LANGUAGES]
    return [(name, colors[name], size / total) for name, size in top]


def card(width: int, height: int, title: str, body: str, t: dict) -> str:
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" '
        f'viewBox="0 0 {width} {height}" role="img" aria-label="{escape(title)}" {FONT}>'
        f'<rect x="0.5" y="0.5" width="{width - 1}" height="{height - 1}" rx="8" '
        f'fill="{t["bg"]}" stroke="{t["border"]}"/>'
        f'<text x="24" y="34" font-size="16" font-weight="600" fill="{t["title"]}">'
        f"{escape(title)}</text>{body}</svg>\n"
    )


def stats_card(stats: list[tuple[str, int]], t: dict) -> str:
    width, step = 840, 840 / len(stats)
    body = ""
    for i, (label, value) in enumerate(stats):
        x = step * (i + 0.5)
        body += (
            f'<text x="{x:.0f}" y="88" font-size="30" font-weight="700" text-anchor="middle" '
            f'fill="{t["text"]}">{number(value)}</text>'
            f'<text x="{x:.0f}" y="112" font-size="13" text-anchor="middle" '
            f'fill="{t["muted"]}">{escape(label)}</text>'
        )
        if i:
            body += (
                f'<line x1="{step * i:.0f}" y1="62" x2="{step * i:.0f}" y2="114" '
                f'stroke="{t["border"]}"/>'
            )
    return card(width, 136, "Meu GitHub em números", body, t)


def languages_card(items: list[tuple[str, str, float]], t: dict) -> str:
    left, span = 24, 367
    body = f'<rect x="{left}" y="54" width="{span}" height="10" rx="5" fill="{t["track"]}"/>'
    body += f'<clipPath id="bar"><rect x="{left}" y="54" width="{span}" height="10" rx="5"/></clipPath>'
    x = float(left)
    for name, color, share in items:
        body += (
            f'<rect x="{x:.2f}" y="54" width="{share * span:.2f}" height="10" fill="{color}" '
            f'clip-path="url(#bar)"/>'
        )
        x += share * span
    for i, (name, color, share) in enumerate(items):
        cx, cy = left + (i % 2) * 190, 96 + (i // 2) * 30
        percent = f"{share * 100:.1f}%".replace(".", ",")
        body += (
            f'<circle cx="{cx + 5}" cy="{cy - 4}" r="5" fill="{color}"/>'
            f'<text x="{cx + 18}" y="{cy}" font-size="13" fill="{t["text"]}">{escape(name)} '
            f'<tspan fill="{t["muted"]}">{percent}</tspan></text>'
        )
    return card(415, 190, "Linguagens nos repositórios públicos", body, t)


def activity_card(months: list[tuple[str, int]], t: dict) -> str:
    base, top, left = 156, 62, 24
    step = 367 / len(months)
    peak = max(total for _, total in months) or 1
    body = f'<line x1="{left}" y1="{base}" x2="391" y2="{base}" stroke="{t["border"]}"/>'
    for i, (label, total) in enumerate(months):
        height = (base - top) * total / peak
        x = left + step * i + step / 2
        if total:
            body += (
                f'<rect x="{x - 9:.1f}" y="{base - height:.1f}" width="18" height="{height:.1f}" '
                f'rx="3" fill="{t["accent"]}"/>'
                f'<text x="{x:.1f}" y="{base - height - 5:.1f}" font-size="10" '
                f'text-anchor="middle" fill="{t["muted"]}">{total}</text>'
            )
        body += (
            f'<text x="{x:.1f}" y="{base + 17}" font-size="11" text-anchor="middle" '
            f'fill="{t["muted"]}">{label}</text>'
        )
    return card(415, 190, "Contribuições por mês", body, t)


def main() -> None:
    user = graphql(QUERY, login=USER)["user"]
    repos = [repo["name"] for repo in user["repositories"]["nodes"]]
    calendar = user["contributionsCollection"]["contributionCalendar"]
    today = date.today().isoformat()
    days = [d for w in calendar["weeks"] for d in w["contributionDays"] if d["date"] <= today]
    stats = [
        ("contribuições no ano", calendar["totalContributions"]),
        ("commits nas branches", commits_in_all_branches(repos, user["id"])),
        ("pull requests", count("issues", f"author:{USER} type:pr is:public")),
        ("repositórios públicos", user["repositories"]["totalCount"]),
        ("dias seguidos (recorde)", longest_streak(days)),
    ]
    items = languages(user["repositories"]["nodes"])
    months = monthly_totals(days)
    OUT.mkdir(parents=True, exist_ok=True)
    for name, theme in THEMES.items():
        (OUT / f"numeros-{name}.svg").write_text(stats_card(stats, theme), encoding="utf-8")
        (OUT / f"linguagens-{name}.svg").write_text(languages_card(items, theme), encoding="utf-8")
        (OUT / f"atividade-{name}.svg").write_text(activity_card(months, theme), encoding="utf-8")
    print(stats, items, months, sep="\n")


if __name__ == "__main__":
    main()
