import http.client
import json
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from typing import Any

PAGE_SIZE = 1000
TREE_DEPTH = 10
REQUEST_TIMEOUT = 30
RETRY_BACKOFF_SECONDS = 2
IDEMPOTENT_METHODS = frozenset({"GET", "PATCH", "DELETE"})


class WikiError(Exception):
    pass


class RenderLimitError(WikiError):
    pass


@dataclass(frozen=True)
class Existing:
    id: str


def error_detail(error: urllib.error.HTTPError) -> str:
    try:
        return error.read().decode(errors="replace")
    except (OSError, http.client.HTTPException):
        return "Antworttext nicht lesbar"


class WikiClient:
    def __init__(self, api_url: str, token: str, locale: str, site_id: str = "", retries: int = 2):
        self.base = f"{api_url}/_api"
        self.token = token
        self.locale = locale
        self.site_id = site_id
        self.retries = retries

    def request(self, method: str, path: str, body: dict[str, Any] | None = None, authorized: bool = True) -> Any:
        headers = {"Accept": "application/json"}
        data = None
        if body is not None:
            data = json.dumps(body).encode()
            headers["Content-Type"] = "application/json"
        if authorized:
            headers["Authorization"] = f"Bearer {self.token}"
        request = urllib.request.Request(f"{self.base}{path}", data=data, headers=headers, method=method)
        last: Exception | None = None
        retries = self.retries if method in IDEMPOTENT_METHODS else 0
        for attempt in range(retries + 1):
            try:
                with urllib.request.urlopen(request, timeout=REQUEST_TIMEOUT) as response:
                    raw = response.read()
                return json.loads(raw) if raw else {}
            except urllib.error.HTTPError as error:
                if method == "DELETE" and error.code == 404 and attempt > 0:
                    return {}
                message = f"HTTP {error.code} von Wiki.js: {error_detail(error)}"
                if error.code == 429:
                    raise RenderLimitError(message) from error
                if error.code < 500:
                    raise WikiError(message) from error
                last = WikiError(message)
            except (OSError, http.client.HTTPException) as error:
                last = WikiError(f"Wiki.js nicht erreichbar: {error}")
            except ValueError as error:
                last = WikiError(f"Ungültige Antwort von Wiki.js: {error}")
            if attempt < retries:
                time.sleep(RETRY_BACKOFF_SECONDS * (attempt + 1))
        raise last or WikiError("Wiki.js nicht erreichbar")

    def site(self) -> str:
        if not self.site_id:
            site = self.request("GET", "/bootstrap", authorized=False).get("site") or {}
            if not site.get("id"):
                raise WikiError("Site-ID nicht ermittelbar, WIKIJS_SITE_ID setzen")
            self.site_id = site["id"]
        return self.site_id

    def pages_path(self, suffix: str = "") -> str:
        return f"/sites/{self.site()}/pages{suffix}"

    def list_pages(self) -> dict[str, Existing]:
        found: dict[str, Existing] = {}
        offset = 0
        while True:
            query = urllib.parse.urlencode(
                {
                    "types": "page",
                    "depth": TREE_DEPTH,
                    "locale": self.locale,
                    "limit": PAGE_SIZE,
                    "offset": offset,
                    "orderBy": "createdAt",
                }
            )
            entries = self.request("GET", f"/sites/{self.site()}/tree?{query}")
            for entry in entries:
                if entry.get("type") != "page":
                    continue
                folder = entry.get("folderPath") or ""
                path = f"{folder}/{entry['fileName']}" if folder else entry["fileName"]
                found[path] = Existing(id=entry["id"])
            if len(entries) < PAGE_SIZE:
                return found
            offset += PAGE_SIZE

    def get_page(self, page_id: str) -> dict[str, Any]:
        page: dict[str, Any] = self.request("GET", self.pages_path(f"/{page_id}?withContent=true"))
        return page

    def create(self, path: str, title: str, content: str, description: str) -> str:
        data = self.request(
            "POST",
            self.pages_path(),
            {
                "path": path,
                "title": title,
                "description": description,
                "editor": "markdown",
                "content": content,
                "locale": self.locale,
                "publishState": "published",
            },
        )
        page_id: str = data["page"]["id"]
        return page_id

    def update(self, page_id: str, title: str, content: str, description: str) -> None:
        self.request(
            "PATCH",
            self.pages_path(f"/{page_id}"),
            {
                "title": title,
                "description": description,
                "content": content,
                "publishState": "published",
                "render": "",
            },
        )

    def queue_render(self, page_id: str) -> None:
        self.request("POST", self.pages_path(f"/{page_id}/render"))

    def delete(self, page_id: str) -> None:
        self.request("DELETE", self.pages_path(f"/{page_id}"))
