"""GitHub Actions: işleri listeler, başlatır, durdurur (workflow'un kendi GH_TOKEN'ıyla)."""
from __future__ import annotations

import os
from datetime import datetime, timezone

from . import net


def _call(method: str, path: str, what: str, **kw):
    repo, token = os.environ.get("GITHUB_REPOSITORY", ""), os.environ.get("GH_TOKEN", "")
    if not (repo and token):
        raise RuntimeError("GitHub erişimi yok")
    r = net.request(method, f"https://api.github.com/repos/{repo}/actions/{path}", what, tries=3,
                    headers={"Authorization": f"Bearer {token}"}, timeout=20, **kw)
    if not r.ok:
        raise RuntimeError(f"GitHub {what}: {r.status_code}")
    return r


def runs(workflow: str, n: int = 10) -> list[dict]:
    return _call("GET", f"workflows/{workflow}/runs", "liste", params={"per_page": n}).json().get("workflow_runs", [])


def active(workflow: str) -> list[dict]:
    return [r for r in runs(workflow) if r["status"] != "completed"]


def start(workflow: str, **inputs) -> None:
    _call("POST", f"workflows/{workflow}/dispatches", "başlatma", json={"ref": "main", "inputs": inputs})


def cancel(run_id: int) -> None:
    _call("POST", f"runs/{run_id}/cancel", "durdurma")


def age_minutes(run: dict) -> float:
    t = datetime.fromisoformat((run.get("run_started_at") or run["created_at"]).replace("Z", "+00:00"))
    return (datetime.now(timezone.utc) - t).total_seconds() / 60
