"""Confluence and Jira links the author gives in the brief: read through the products' own REST interfaces, with a token from the environment.

A browser link to an internal wiki page or ticket cannot be read by a plain download: it answers with a sign-in page. With a token (see below) the page itself
comes back: the Confluence page with its child pages, a Jira issue with its description and comments, or the issues a Jira search link lists. Without a token
the reader says so in plain words (and the author can export the page as PDF or Word and upload it instead). Nothing is ever sent anywhere but the host named in the link.

Settings (backend/.env or the environment):
  ATLASSIAN_TOKEN                   a personal access token (Confluence / Jira Server or Data Center): sent as a bearer token
  ATLASSIAN_EMAIL + ATLASSIAN_API_TOKEN   an Atlassian Cloud account and its API token: sent as basic authentication
  CONFLUENCE_TOKEN / JIRA_TOKEN     the same per product, when the two differ
  ATLASSIAN_HOSTS                   comma separated host names that are allowed (default: every host whose name has confluence, jira or atlassian in it)
"""
from __future__ import annotations

import base64
import html as _html
import os
import re
from urllib.parse import parse_qs, unquote, urlparse

_ISSUE = re.compile(r"/browse/([A-Z][A-Z0-9_]+-\d+)", re.I)
_ISSUE_Q = re.compile(r"selectedIssue=([A-Z][A-Z0-9_]+-\d+)", re.I)
_PROJECT = re.compile(r"/(?:projects|browse)/([A-Z][A-Z0-9_]+)/?(?:[?#].*)?$", re.I)
_PAGE_ID = re.compile(r"/pages/(\d+)")


class NeedsSignIn(Exception):
    """The link leads to a page behind a sign-in that this tool has no way to pass."""


def _tag_text(raw: str) -> str:
    return " ".join(_html.unescape(re.sub(r"<[^>]+>", " ", raw or "")).split())


class AtlassianClient:
    def __init__(self, env: dict | None = None, transport=None, timeout: float = 30.0):
        e = env if env is not None else os.environ
        self.hosts = {h.strip().lower() for h in (e.get("ATLASSIAN_HOSTS") or "").split(",") if h.strip()}
        self.tokens = {"confluence": e.get("CONFLUENCE_TOKEN") or e.get("ATLASSIAN_TOKEN") or "", "jira": e.get("JIRA_TOKEN") or e.get("ATLASSIAN_TOKEN") or ""}
        self.email, self.api_token = e.get("ATLASSIAN_EMAIL", ""), e.get("ATLASSIAN_API_TOKEN", "")
        self.transport, self.timeout = transport, timeout

    # ------------------------------------------------------------------ which links
    def product(self, url: str) -> str | None:
        """'confluence', 'jira' or None for a link that is neither."""
        try:
            u = urlparse(url)
        except ValueError:
            return None
        host = (u.hostname or "").lower()
        if u.scheme not in ("http", "https") or not host:
            return None
        if self.hosts:
            if host not in self.hosts:
                return None
        elif not any(k in host for k in ("confluence", "jira", "atlassian")):
            return None
        path = u.path.lower()
        if "/wiki" in path or "confluence" in host or "/display/" in path or "/spaces/" in path or "viewpage.action" in path or "/pages/" in path:
            return "confluence"
        if "jira" in host or "/browse/" in path or "/projects/" in path or "jql" in u.query.lower() or "/issues" in path or "/jira/" in path:
            return "jira"
        return "confluence" if "confluence" in host else "jira" if "atlassian.net" in host or "jira" in host else None

    def matches(self, url: str) -> bool:
        return self.product(url) is not None

    # ------------------------------------------------------------------ http
    def _headers(self, product: str) -> dict:
        h = {"Accept": "application/json", "User-Agent": "COE4-Committee-Assistant/0.1"}
        if self.email and self.api_token:
            h["Authorization"] = "Basic " + base64.b64encode(f"{self.email}:{self.api_token}".encode()).decode()
        elif self.tokens.get(product):
            h["Authorization"] = "Bearer " + self.tokens[product]
        return h

    def _get(self, product: str, base: str, path: str, params: dict | None = None) -> dict:
        import httpx
        if not (self.email and self.api_token) and not self.tokens.get(product):
            raise NeedsSignIn(f"The {product.title()} link needs a sign-in. Set ATLASSIAN_TOKEN (or {product.upper()}_TOKEN) in backend/.env, or export the page as PDF or Word and upload that.")
        with httpx.Client(transport=self.transport, timeout=self.timeout, follow_redirects=False) as c:
            r = c.get(base + path, params=params, headers=self._headers(product))
        if r.status_code in (301, 302, 303, 307, 308, 401, 403):
            raise NeedsSignIn(f"{product.title()} did not accept the token (HTTP {r.status_code}). Check ATLASSIAN_TOKEN and that it may read this page.")
        if r.status_code == 404:
            raise ValueError(f"{product.title()}: the page or issue was not found (HTTP 404), or the token cannot see it")
        r.raise_for_status()
        return r.json()

    # ------------------------------------------------------------------ fetch
    def fetch(self, url: str) -> tuple[str, bytes]:
        """(file name, content) of the linked page or issues: HTML for a wiki page, Markdown for Jira. The reader treats it like any uploaded file."""
        prod = self.product(url)
        if prod is None:
            raise ValueError("not a Confluence or Jira link")
        u = urlparse(url)
        origin = f"{u.scheme}://{u.netloc}"
        return self._confluence(url, u, origin) if prod == "confluence" else self._jira(url, u, origin)

    def _confluence(self, url: str, u, origin: str) -> tuple[str, bytes]:
        q = parse_qs(u.query)
        ctx_path = "/wiki" if u.path.startswith("/wiki") or u.netloc.endswith("atlassian.net") else ""
        base = origin + ctx_path
        page_id = (q.get("pageId") or [None])[0] or (m.group(1) if (m := _PAGE_ID.search(u.path)) else None)
        exp = "body.export_view,version,space"
        if page_id:
            page = self._get("confluence", base, f"/rest/api/content/{page_id}", {"expand": exp})
        else:
            m = re.search(r"/display/([^/]+)/([^/?#]+)", u.path)
            if not m:
                raise ValueError("this Confluence link names no page (expected .../pages/<id>/..., viewpage.action?pageId=<id> or /display/<space>/<title>)")
            space, title = unquote(m.group(1)), unquote(m.group(2)).replace("+", " ")
            res = self._get("confluence", base, "/rest/api/content", {"spaceKey": space, "title": title, "expand": exp, "limit": 1}).get("results") or []
            if not res:
                raise ValueError(f"Confluence: no page '{title}' in space '{space}'")
            page = res[0]
        parts = [self._page_html(page)]
        try:  # the child pages: a space of notes or a decision log is usually one page with children
            kids = self._get("confluence", base, f"/rest/api/content/{page['id']}/child/page", {"expand": exp, "limit": 12}).get("results") or []
            parts += [self._page_html(k) for k in kids]
        except (ValueError, NeedsSignIn):
            pass
        title = page.get("title", "confluence")
        name = re.sub(r"[^\w\- .]+", "_", f"Confluence {title}")[:80].strip() + ".html"
        return name, ("<html><body>" + "".join(parts) + "</body></html>").encode("utf-8")

    @staticmethod
    def _page_html(page: dict) -> str:
        body = ((page.get("body") or {}).get("export_view") or {}).get("value", "")
        when = ((page.get("version") or {}).get("when") or "")[:10]
        by = ((page.get("version") or {}).get("by") or {}).get("displayName", "")
        meta = f"Confluence page, space {((page.get('space') or {}).get('key') or '')}, last changed {when} {('by ' + by) if by else ''}".strip()
        return f"<h1>{_html.escape(page.get('title', ''))}</h1><p>{_html.escape(meta)}</p>{body}"

    def _jira(self, url: str, u, origin: str) -> tuple[str, bytes]:
        q = parse_qs(u.query)
        fields = "summary,description,status,priority,assignee,reporter,duedate,labels,components,fixVersions,issuetype,created,updated,resolution,parent,comment,issuelinks"
        key = (m.group(1) if (m := _ISSUE.search(u.path)) else None) or (m.group(1) if (m := _ISSUE_Q.search(u.query)) else None)
        if key:
            d = self._get("jira", origin, f"/rest/api/2/issue/{key.upper()}", {"fields": fields})
            return f"Jira {key.upper()}.md", self._issue_md(d).encode("utf-8")
        jql = (q.get("jql") or [None])[0]
        if not jql and (m := _PROJECT.search(u.path)):
            jql = f"project = {m.group(1).upper()} ORDER BY updated DESC"
        if not jql and (fid := (q.get("filter") or [None])[0]):
            jql = f"filter = {fid}"
        if not jql:
            raise ValueError("this Jira link names no issue, project or search (expected .../browse/KEY-123, .../projects/KEY or a link with jql=)")
        res = self._get("jira", origin, "/rest/api/2/search", {"jql": jql, "maxResults": 60, "fields": "summary,status,priority,assignee,duedate,issuetype,updated,labels,parent"})
        rows = ["| Key | Type | Status | Priority | Assignee | Due | Summary |", "|---|---|---|---|---|---|---|"]
        for it in res.get("issues", []):
            f = it.get("fields", {})
            rows.append("| " + " | ".join([it["key"], (f.get("issuetype") or {}).get("name", ""), (f.get("status") or {}).get("name", ""), (f.get("priority") or {}).get("name", ""),
                                            (f.get("assignee") or {}).get("displayName", ""), f.get("duedate") or "", (f.get("summary") or "").replace("|", "/")]) + " |")
        head = f"# Jira search: {jql}\n\n{res.get('total', len(rows) - 2)} issues found, the first {len(rows) - 2} shown.\n\n"
        return "Jira Suche.md", (head + "\n".join(rows)).encode("utf-8")

    @staticmethod
    def _issue_md(d: dict) -> str:
        f = d.get("fields", {})
        nm = lambda x: (x or {}).get("displayName") or (x or {}).get("name") or ""  # noqa: E731
        lines = [f"# {d.get('key')}: {f.get('summary', '')}", "",
                 f"Type: {nm(f.get('issuetype'))} | Status: {nm(f.get('status'))} | Priority: {nm(f.get('priority'))} | Resolution: {nm(f.get('resolution'))}",
                 f"Assignee: {nm(f.get('assignee'))} | Reporter: {nm(f.get('reporter'))} | Due: {f.get('duedate') or '-'} | Created: {(f.get('created') or '')[:10]} | Updated: {(f.get('updated') or '')[:10]}"]
        if f.get("labels"):
            lines.append("Labels: " + ", ".join(f["labels"]))
        if f.get("components"):
            lines.append("Components: " + ", ".join(c.get("name", "") for c in f["components"]))
        if f.get("fixVersions"):
            lines.append("Fix versions: " + ", ".join(v.get("name", "") for v in f["fixVersions"]))
        if f.get("parent"):
            lines.append(f"Parent: {f['parent'].get('key')} {(f['parent'].get('fields') or {}).get('summary', '')}")
        lines += ["", "## Description", "", f.get("description") or "(none)"]
        for lk in f.get("issuelinks") or []:
            other = lk.get("outwardIssue") or lk.get("inwardIssue") or {}
            lines.append(f"- Link ({(lk.get('type') or {}).get('name', '')}): {other.get('key', '')} {(other.get('fields') or {}).get('summary', '')}")
        comments = (f.get("comment") or {}).get("comments") or []
        if comments:
            lines += ["", "## Comments", ""]
            for c in comments[-25:]:
                lines.append(f"- {nm(c.get('author'))}, {(c.get('created') or '')[:10]}: {c.get('body', '')}")
        return "\n".join(lines)
