"""
Workspace-wide Toggl reads: everyone's time, clients, members and projects.

The original tools in server.py use /me endpoints, which only see the token
owner's own entries. These use the workspace and Reports v3 APIs, which return
every member's time when the token belongs to a workspace admin.

Everything here returns plain dicts so the MCP tools can serialize them as JSON
for unattended consumers (e.g. the staff plan sync).
"""

import asyncio
import base64
import os
from datetime import date, timedelta
from typing import Any, Dict, List, Optional, Tuple

import aiohttp

API_BASE = "https://api.track.toggl.com/api/v9"
REPORTS_BASE = "https://api.track.toggl.com/reports/api/v3"

MAX_RANGE_DAYS = 366           # Reports API limit is one year per request
DETAILED_PAGE_SIZE = 1000
DETAILED_MAX_PAGES = 200       # 200k entries; a guard against runaway paging
PROJECTS_PAGE_SIZE = 200

GROUPINGS = {
    # name -> key fields (besides seconds) that rows are summed over
    "entry": None,
    "user_client_project_day": ("date", "user_id", "client_id", "project_id"),
    "user_client_project": ("user_id", "client_id", "project_id"),
    "user_client": ("user_id", "client_id"),
    "user": ("user_id",),
    "client": ("client_id",),
}


class TogglError(Exception):
    pass


class TogglWorkspace:
    """Async Toggl client scoped to one workspace, with retry on rate limits."""

    def __init__(self, api_token: str, workspace_id: Optional[int] = None):
        auth = base64.b64encode(f"{api_token}:api_token".encode()).decode()
        self._headers = {"Authorization": f"Basic {auth}", "Content-Type": "application/json"}
        self._session: Optional[aiohttp.ClientSession] = None
        self.workspace_id = workspace_id or int(os.getenv("TOGGL_WORKSPACE_ID", "0") or 0) or None

    async def __aenter__(self):
        self._session = aiohttp.ClientSession(headers=self._headers, timeout=aiohttp.ClientTimeout(total=120))
        if not self.workspace_id:
            me = await self._get(f"{API_BASE}/me")
            self.workspace_id = me.get("default_workspace_id")
            if not self.workspace_id:
                raise TogglError("No workspace_id given and the token has no default workspace.")
        return self

    async def __aexit__(self, *exc):
        if self._session:
            await self._session.close()

    async def _request(self, method: str, url: str, **kwargs) -> Tuple[Any, Dict[str, str]]:
        assert self._session is not None
        for attempt in range(6):
            async with self._session.request(method, url, **kwargs) as resp:
                if resp.status == 429 or resp.status >= 500:
                    if attempt == 5:
                        raise TogglError(f"Toggl {resp.status} on {url} after retries: {await resp.text()}")
                    wait = float(resp.headers.get("Retry-After") or 0) or min(2 ** attempt, 30)
                    await asyncio.sleep(wait)
                    continue
                if resp.status == 402:
                    raise TogglError(f"Toggl says this needs a higher plan (402) for {url}.")
                if resp.status in (401, 403):
                    raise TogglError(
                        f"Not authorized ({resp.status}) for {url}. Workspace-wide reports need a "
                        f"workspace admin's token. Toggl said: {await resp.text()}"
                    )
                if resp.status >= 400:
                    raise TogglError(f"Toggl {resp.status} on {url}: {await resp.text()}")
                body = await resp.json(content_type=None)
                return body, {k.lower(): v for k, v in resp.headers.items()}
        raise TogglError("unreachable")

    async def _get(self, url: str, params: Optional[Dict[str, Any]] = None) -> Any:
        body, _ = await self._request("GET", url, params=params)
        return body

    # ---- metadata -------------------------------------------------------

    async def members(self) -> List[Dict[str, Any]]:
        """Everyone in the workspace, including deactivated members."""
        users = await self._get(f"{API_BASE}/workspaces/{self.workspace_id}/users") or []
        return [
            {
                "user_id": u.get("id"),
                "name": u.get("fullname"),
                "email": u.get("email"),
                "active": bool(u.get("is_active", not u.get("inactive", False))),
                "admin": bool(u.get("is_admin")),
                "role": u.get("role"),
            }
            for u in users
        ]

    async def clients(self) -> List[Dict[str, Any]]:
        rows = await self._get(f"{API_BASE}/workspaces/{self.workspace_id}/clients", {"status": "both"}) or []
        return [
            {"client_id": c.get("id"), "name": c.get("name"), "archived": bool(c.get("archived"))}
            for c in rows
        ]

    async def projects(self) -> List[Dict[str, Any]]:
        clients = {c["client_id"]: c["name"] for c in await self.clients()}
        out: List[Dict[str, Any]] = []
        for page in range(1, 100):
            batch = await self._get(
                f"{API_BASE}/workspaces/{self.workspace_id}/projects",
                {"active": "both", "per_page": PROJECTS_PAGE_SIZE, "page": page},
            ) or []
            for p in batch:
                cid = p.get("client_id") or p.get("cid")
                out.append({
                    "project_id": p.get("id"),
                    "name": p.get("name"),
                    "client_id": cid,
                    "client_name": clients.get(cid),
                    "active": bool(p.get("active")),
                    "billable": bool(p.get("billable")),
                })
            if len(batch) < PROJECTS_PAGE_SIZE:
                break
        return out

    # ---- time -----------------------------------------------------------

    async def detailed_entries(
        self,
        start_date: str,
        end_date: str,
        user_ids: Optional[List[int]] = None,
        client_ids: Optional[List[int]] = None,
        project_ids: Optional[List[int]] = None,
    ) -> List[Dict[str, Any]]:
        """Every time entry in the range for everyone (Reports v3 detailed search).

        Paged by first_row_number alone; also sending X-Next-ID as first_id stops
        the walk early (verified against the live API, Oct 2026).
        """
        body: Dict[str, Any] = {
            "start_date": start_date,
            "end_date": end_date,
            "enrich_response": True,
            "page_size": DETAILED_PAGE_SIZE,
            "order_by": "date",
            "order_dir": "ASC",
        }
        if user_ids:
            body["user_ids"] = user_ids
        if client_ids:
            body["client_ids"] = client_ids
        if project_ids:
            body["project_ids"] = project_ids

        url = f"{REPORTS_BASE}/workspace/{self.workspace_id}/search/time_entries"
        out: List[Dict[str, Any]] = []
        for _ in range(DETAILED_MAX_PAGES):
            data, headers = await self._request("POST", url, json=body)
            for g in data or []:
                for te in g.get("time_entries") or []:
                    out.append({
                        "entry_id": te.get("id"),
                        "start": te.get("start"),
                        "stop": te.get("stop"),
                        "date": str(te.get("start") or "")[:10],
                        "seconds": int(te.get("seconds") or 0),
                        "user_id": g.get("user_id"),
                        "user_name": g.get("username"),
                        "email": g.get("email"),
                        "project_id": g.get("project_id"),
                        "project_name": g.get("project_name"),
                        "client_name": g.get("client_name"),
                        "description": g.get("description"),
                        "billable": g.get("billable"),
                    })
            next_row = headers.get("x-next-row-number")
            if not next_row:
                return out
            body["first_row_number"] = int(next_row)
        raise TogglError(
            f"Stopped after {DETAILED_MAX_PAGES} pages ({len(out)} entries). Narrow the date range."
        )


def validate_range(start_date: str, end_date: str) -> Tuple[str, str]:
    """Parse YYYY-MM-DD dates (end inclusive). Defaults: last full Mon-Sun week."""
    if not start_date and not end_date:
        today = date.today()
        last_monday = today - timedelta(days=today.weekday() + 7)
        return last_monday.isoformat(), (last_monday + timedelta(days=6)).isoformat()
    try:
        s = date.fromisoformat(start_date)
        e = date.fromisoformat(end_date) if end_date else date.today()
    except ValueError:
        raise TogglError("Dates must be YYYY-MM-DD.")
    if e < s:
        raise TogglError("end_date is before start_date.")
    if (e - s).days + 1 > MAX_RANGE_DAYS:
        raise TogglError(f"Range is over {MAX_RANGE_DAYS} days; split it into smaller requests.")
    return s.isoformat(), e.isoformat()


def parse_ids(value: str) -> Optional[List[int]]:
    """'1, 2,3' -> [1, 2, 3]; '' -> None."""
    if not value or not str(value).strip():
        return None
    try:
        return [int(x) for x in str(value).replace(" ", "").split(",") if x]
    except ValueError:
        raise TogglError(f"Expected comma-separated numeric ids, got {value!r}.")


async def team_time(
    ws: TogglWorkspace,
    start_date: str,
    end_date: str,
    group_by: str,
    user_ids: Optional[List[int]] = None,
    client_ids: Optional[List[int]] = None,
    project_ids: Optional[List[int]] = None,
    compact: bool = False,
) -> Dict[str, Any]:
    if group_by not in GROUPINGS:
        raise TogglError(f"group_by must be one of: {', '.join(GROUPINGS)}.")

    entries, projects, members = await asyncio.gather(
        ws.detailed_entries(start_date, end_date, user_ids, client_ids, project_ids),
        ws.projects(),
        ws.members(),
    )
    project_by_id = {p["project_id"]: p for p in projects}
    member_by_id = {m["user_id"]: m for m in members}

    # Detailed rows carry client_name but not client_id; take it from the project.
    for e in entries:
        p = project_by_id.get(e["project_id"]) or {}
        e["client_id"] = p.get("client_id")
        e["client_name"] = e["client_name"] or p.get("client_name")
        if not e["email"]:
            e["email"] = (member_by_id.get(e["user_id"]) or {}).get("email")

    keys = GROUPINGS[group_by]
    if keys is None:
        columns = ["entry_id", "date", "start", "stop", "user_id", "user_name", "email",
                   "client_id", "client_name", "project_id", "project_name", "description",
                   "billable", "seconds"]
        rows = [[e[c] for c in columns] for e in entries]
    else:
        totals: Dict[Tuple, Dict[str, Any]] = {}
        for e in entries:
            k = tuple(e[f] for f in keys)
            if k not in totals:
                totals[k] = {**{f: e[f] for f in keys}, "seconds": 0,
                             "user_name": e["user_name"], "email": e["email"],
                             "client_name": e["client_name"], "project_name": e["project_name"]}
            totals[k]["seconds"] += e["seconds"]
        label_cols = {"user_id": ["user_name", "email"], "client_id": ["client_name"],
                      "project_id": ["project_name"]}
        columns = []
        for f in keys:
            columns.append(f)
            columns.extend(label_cols.get(f, []))
        columns.append("seconds")
        rows = sorted(([t[c] for c in columns] for t in totals.values()),
                      key=lambda r: tuple("" if v is None else str(v) for v in r[:-1]))

    if compact:
        # Names move to lookup tables keyed by id; rows keep only ids, dates and seconds.
        name_cols = {"user_name", "email", "client_name", "project_name"}
        keep = [i for i, c in enumerate(columns) if c not in name_cols]
        users, clients, projs = {}, {}, {}
        for e in entries:
            users.setdefault(e["user_id"], {"name": e["user_name"], "email": e["email"]})
            if e["client_id"] is not None:
                clients.setdefault(e["client_id"], e["client_name"])
            if e["project_id"] is not None:
                projs.setdefault(e["project_id"], {"name": e["project_name"], "client_id": e["client_id"]})
        columns = [columns[i] for i in keep]
        rows = [[r[i] for i in keep] for r in rows]

    total_seconds = sum(e["seconds"] for e in entries)
    result = {
        "workspace_id": ws.workspace_id,
        "start_date": start_date,
        "end_date": end_date,
        "group_by": group_by,
        "entry_count": len(entries),
        "total_seconds": total_seconds,
        "total_hours": round(total_seconds / 3600, 2),
        "columns": columns,
        "rows": rows,
    }
    if compact:
        result["users"] = users
        result["clients"] = clients
        result["projects"] = projs
    return result
