"""Workflow: release watcher.

Periodically checks the watched GitHub repos for a new latest release and, when
one appears that hasn't been announced yet, posts an update to a Slack channel
(default ``#system-updates``). The post includes a short, LLM-generated summary
of what shipped in the release ("what we did in this launch").

State model — durable Postgres cursor:
the last-announced tag per repo is stored in the ``release_watcher_cursor`` table
(auto-created on first run). Each tick *atomically claims* a tag before posting via
a single conditional upsert (``ON CONFLICT ... DO UPDATE ... WHERE last_tag IS
DISTINCT FROM EXCLUDED``). Only the run whose claim actually changed the row goes on
to post. This is the dedup gate: even if two ticks overlap or a redeploy fires a
catch-up tick, exactly one of them wins the claim, so the release is announced once.
If the post then fails, the claim is rolled back to the previously-seen tag so a
later tick retries (at-least-once, never silently drops an update).

Configuration (env on the API/workflow-executor, or per-run ``input``):
- ``RELEASE_WATCHER_REPOS``           comma-separated ``owner/name`` list
- ``RELEASE_WATCHER_CHANNEL``         Slack channel name or ID
- ``RELEASE_WATCHER_INTERVAL_SECONDS` poll cadence (default 900s = 15m)
- ``RELEASE_WATCHER_ENABLED``         "0"/"false" to disable the schedule
- ``GITHUB_TOKEN`` / ``GITHUB_PAT``   optional, for private repos / rate limits
"""

from __future__ import annotations

import os
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from api.workflow_engine import WorkflowContext

WORKFLOW_NAME = "release_watcher"


def _env_repos() -> list[str]:
    raw = (os.getenv("RELEASE_WATCHER_REPOS") or "").strip()
    if raw:
        return [r.strip() for r in raw.split(",") if r.strip()]
    # Defaults: the repos this deployment tracks (see repoCache in Helm values).
    return ["Layr-Labs/d-inference", "paradigmxyz/centaur"]


def _env_interval() -> int:
    raw = (os.getenv("RELEASE_WATCHER_INTERVAL_SECONDS") or "").strip()
    try:
        val = int(raw)
        return val if val > 0 else 900
    except (TypeError, ValueError):
        return 900


def _enabled() -> bool:
    return (os.getenv("RELEASE_WATCHER_ENABLED") or "1").strip().lower() not in {
        "0",
        "false",
        "no",
    }


WATCHED_REPOS = _env_repos()
# Default to the channel *ID* (not name) so posting/history skips the
# conversations.list name->ID resolution, which needs channels:read /
# groups:read scopes the bot token currently lacks. #system-updates = C0B66V35ULF.
SLACK_CHANNEL = (os.getenv("RELEASE_WATCHER_CHANNEL") or "C0B66V35ULF").strip()

# Recurring schedule. ``no_delivery`` because the handler posts to Slack itself
# rather than relying on agent-turn delivery; ``slack_channel`` is still recorded
# for observability/overrides.
SCHEDULE = {
    "schedule_id": "release_watcher",
    "interval_seconds": _env_interval(),
    "enabled": _enabled(),
    "slack_channel": SLACK_CHANNEL,
    "no_delivery": True,
}

CURSOR_TABLE = "release_watcher_cursor"

# Cap how much release-notes text we feed the summarizer / fall back to, so a
# release body full of hashes/metallib lines can't blow up the prompt or the post.
_SUMMARY_INPUT_CHARS = 4000
_SUMMARY_FALLBACK_CHARS = 500


def _github_headers() -> dict[str, str]:
    headers = {
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
        "User-Agent": "centaur-release-watcher",
    }
    token = (os.getenv("GITHUB_TOKEN") or os.getenv("GITHUB_PAT") or "").strip()
    if token:
        headers["Authorization"] = f"Bearer {token}"
    return headers


async def _fetch_latest_releases(repos: list[str]) -> list[dict[str, Any]]:
    """Return the latest published release for each repo (None entries dropped).

    Result is JSON-serializable so it can be checkpointed by ``ctx.step``.
    """
    import httpx

    out: list[dict[str, Any]] = []
    async with httpx.AsyncClient(timeout=20.0, headers=_github_headers()) as client:
        for repo in repos:
            try:
                resp = await client.get(
                    f"https://api.github.com/repos/{repo}/releases/latest"
                )
            except httpx.HTTPError as exc:
                out.append({"repo": repo, "error": f"request_failed: {exc}"})
                continue
            if resp.status_code == 404:
                # No published releases yet (or repo not visible) — skip quietly.
                continue
            if resp.status_code != 200:
                out.append({"repo": repo, "error": f"http_{resp.status_code}"})
                continue
            data = resp.json()
            tag = str(data.get("tag_name") or "").strip()
            if not tag:
                continue
            out.append(
                {
                    "repo": repo,
                    "tag": tag,
                    "name": str(data.get("name") or "").strip(),
                    "url": str(data.get("html_url") or "").strip(),
                    "published_at": str(data.get("published_at") or "").strip(),
                    "prerelease": bool(data.get("prerelease")),
                    # Raw release notes; summarized at post time.
                    "body": str(data.get("body") or "").strip(),
                }
            )
    return out


async def _ensure_cursor_table(pool) -> None:
    await pool.execute(
        f"CREATE TABLE IF NOT EXISTS {CURSOR_TABLE} ("
        "  repo text PRIMARY KEY,"
        "  last_tag text NOT NULL,"
        "  updated_at timestamptz NOT NULL DEFAULT now()"
        ")"
    )


async def _read_cursor(pool) -> dict[str, str]:
    rows = await pool.fetch(f"SELECT repo, last_tag FROM {CURSOR_TABLE}")
    return {r["repo"]: r["last_tag"] for r in rows}


async def _claim_release(pool, repo: str, tag: str) -> bool:
    """Atomically claim ``repo@tag`` for announcement.

    Single conditional upsert: insert the row, or update it only when the stored
    tag differs from ``tag``. Postgres takes a row lock for the duration of the
    ``ON CONFLICT DO UPDATE``, so concurrent ticks serialize and exactly one sees
    a row actually change. Returns True iff *this* call changed the row (i.e. won
    the claim) and is therefore responsible for posting. This is what prevents the
    duplicate Slack messages two overlapping runs would otherwise send.
    """
    status = await pool.execute(
        f"INSERT INTO {CURSOR_TABLE} (repo, last_tag, updated_at) "
        "VALUES ($1, $2, now()) "
        "ON CONFLICT (repo) DO UPDATE SET last_tag = EXCLUDED.last_tag, updated_at = now() "
        f"WHERE {CURSOR_TABLE}.last_tag IS DISTINCT FROM EXCLUDED.last_tag",
        repo,
        tag,
    )
    # asyncpg returns a command tag like "INSERT 0 1" (1 row) or "INSERT 0 0" (no-op).
    return str(status).strip().endswith(" 1")


async def _write_cursor(pool, repo: str, tag: str) -> None:
    await pool.execute(
        f"INSERT INTO {CURSOR_TABLE} (repo, last_tag, updated_at) "
        "VALUES ($1, $2, now()) "
        "ON CONFLICT (repo) DO UPDATE SET last_tag = EXCLUDED.last_tag, updated_at = now()",
        repo,
        tag,
    )


async def _summarize_release(ctx, rel: dict[str, Any]) -> str:
    """Best-effort 1-2 sentence summary of what shipped in this release.

    Wrapped in ``ctx.step`` by the caller so it's cached across retries. Falls back
    to a trimmed release body if the agent turn is unavailable or errors.
    """
    body = (rel.get("body") or "").strip()
    if not body:
        return ""
    title = rel.get("name") or rel.get("tag")
    prompt = (
        "Summarize this GitHub release in 1-2 plain sentences for a Slack changelog. "
        "Say what changed for users; skip checksums, binary/bundle hashes, file lists, "
        "and boilerplate. No preamble, just the summary.\n\n"
        f"Repo: {rel.get('repo')}\nRelease: {title}\n\n{body[:_SUMMARY_INPUT_CHARS]}"
    )
    try:
        res = await ctx.agent_turn(prompt)
        summary = str((res or {}).get("result_text") or "").strip()
        if summary:
            return summary
    except Exception:
        pass
    # Fallback: trimmed raw notes so we still say *something* about the launch.
    trimmed = body[:_SUMMARY_FALLBACK_CHARS]
    return trimmed + ("…" if len(body) > _SUMMARY_FALLBACK_CHARS else "")


def _format_message(new_releases: list[dict[str, Any]]) -> str:
    lines = ["*:rocket: New release(s) detected*", ""]
    for rel in new_releases:
        repo = rel["repo"]
        tag = rel["tag"]
        title = rel.get("name") or tag
        url = rel.get("url")
        pre = " _(pre-release)_" if rel.get("prerelease") else ""
        link = f"<{url}|{title}>" if url else title
        # The literal ``repo@tag`` token is the durable journal marker.
        lines.append(f"• `{repo}@{tag}` — {link}{pre}")
        summary = (rel.get("summary") or "").strip()
        if summary:
            # Render each line as a Slack blockquote under the release.
            for sline in summary.splitlines():
                lines.append(f"> {sline}")
        lines.append("")
    return "\n".join(lines).rstrip()


async def handler(inp: dict[str, Any], ctx: WorkflowContext) -> dict[str, Any]:
    inp = inp if isinstance(inp, dict) else {}
    channel = str(inp.get("slack_channel") or SLACK_CHANNEL)
    repos = inp.get("repos") or WATCHED_REPOS
    pool = ctx._pool

    await _ensure_cursor_table(pool)

    releases = await ctx.step("fetch_releases", lambda: _fetch_latest_releases(repos))
    found = [r for r in releases if r.get("tag")]
    if not found:
        return {"checked": len(repos), "found": 0, "new": 0}

    # Prev tags (for rollback on post failure) and a cheap pre-filter.
    cursor = await _read_cursor(pool)
    candidates = [r for r in found if cursor.get(r["repo"]) != r["tag"]]
    if not candidates:
        return {"checked": len(repos), "found": len(found), "new": 0}

    # Atomic claim is the dedup gate: only releases this run actually transitions
    # get posted. A concurrent/duplicate tick that lost the race claims nothing.
    claimed = [r for r in candidates if await _claim_release(pool, r["repo"], r["tag"])]
    if not claimed:
        return {"checked": len(repos), "found": len(found), "new": 0, "deduped": True}

    # Summarize what shipped (per-release, cached via ctx.step).
    for rel in claimed:
        rel["summary"] = await ctx.step(
            f"summarize_{rel['repo']}@{rel['tag']}",
            lambda rel=rel: _summarize_release(ctx, rel),
        )

    text = _format_message(claimed)
    try:
        await ctx.post_to_slack(channel, text)
    except Exception as exc:  # channel missing / bot not invited — don't fail the run
        # Roll the claim back to the previously-seen tag so a later tick retries.
        for rel in claimed:
            await _write_cursor(pool, rel["repo"], cursor.get(rel["repo"], ""))
        return {
            "checked": len(repos),
            "found": len(found),
            "new": len(claimed),
            "posted": False,
            "error": str(exc),
        }

    return {
        "checked": len(repos),
        "found": len(found),
        "new": len(claimed),
        "posted": True,
        "tags": [f"{r['repo']}@{r['tag']}" for r in claimed],
    }
