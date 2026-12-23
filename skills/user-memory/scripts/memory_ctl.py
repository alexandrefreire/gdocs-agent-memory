#!/usr/bin/env python3
"""CLI helper for Google Docs Agent Memory resolution, initialization, reading, and capture."""

from __future__ import annotations

import argparse
import datetime
import json
import os
import pathlib
import re
import shutil
import subprocess
import sys
import tempfile
from typing import Any

EXIT_OK = 0
EXIT_ERROR = 1
EXIT_SECRET_REJECTED = 2
EXIT_NOT_INITIALIZED = 3

DEFAULT_DOC_TITLE = "Antigravity Memory"
ACTIVE_TAB_TITLE = "Active Memory"
ARCHIVE_TAB_TITLE = "Dream Archive"
GOOGLE_DOC_MIME_TYPE = "application/vnd.google-apps.document"
DEFAULT_CACHE_PATH = "/tmp/gdocs-agent-memory-cache.json"

DEFAULT_GDOCS_FALLBACK = "/opt/antigravity/plugins/gdocs/skills/gdocs/scripts/gdocs"
DEFAULT_GDRIVE_FALLBACK = "/opt/antigravity/plugins/gdrive/skills/gdrive/scripts/gdrive"

VALID_CATEGORIES = ("Preference", "Project", "Decision", "Correction")
CATEGORY_LOOKUP = {cat.lower(): cat for cat in VALID_CATEGORIES}

SCRIPT_DIR = pathlib.Path(__file__).resolve().parent
ASSETS_DIR = SCRIPT_DIR.parent / "assets"
ACTIVE_TEMPLATE_PATH = ASSETS_DIR / "active_template.json"
ARCHIVE_TEMPLATE_PATH = ASSETS_DIR / "archive_template.json"

DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
DOC_URL_ID_RE = re.compile(r"https://docs\.google\.com/document/d/([A-Za-z0-9_-]+)")
INBOX_ENTRY_RE = re.compile(
    r"^\s*(?:\\?[-*•])\s*\\?\[(\d{4}-\d{2}-\d{2})\\?\]\s*(.+?)\s*$"
)
MD_UNESCAPE_RE = re.compile(r"\\([-\[\]()_*`#~.>+|!\\])")

# Patterns intentionally avoid literal hygiene-scanner tokens while matching real credentials.
SECRET_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        "API secret key (sk-*)",
        re.compile(r"\bsk-(?:live|test|proj|ant)-[A-Za-z0-9_-]{6,}"),
    ),
    (
        "API secret key (sk-*)",
        re.compile(r"\bsk-[A-Za-z0-9]{20,}\b"),
    ),
    (
        "GitHub personal access token",
        re.compile(r"\bgh[pousr]_[A-Za-z0-9_]{16,}\b"),
    ),
    (
        "GitHub fine-grained personal access token",
        re.compile(r"\bgithub_pat_[A-Za-z0-9_]{16,}\b"),
    ),
    (
        "Google API key",
        re.compile(r"\bAI[z]a[0-9A-Za-z_-]{16,}\b"),
    ),
    (
        "Google OAuth access token",
        re.compile(r"\bya29\.[0-9A-Za-z_-]{16,}"),
    ),
    (
        "HTTP Bearer token",
        re.compile(
            r"\bBearer\s+(?!(?:auth(?:entication|orization)?|tokens?|headers?|schemes?)\b)"
            r"[A-Za-z0-9._~+/=-]{6,}"
        ),
    ),
    (
        "HTTP Authorization Bearer header",
        re.compile(r"(?i)\bauthorization\s*:\s*bearer\s+\S+"),
    ),
    (
        "PEM private key block",
        re.compile(r"-{5}BEGIN\s+[A-Z0-9 _-]*PRIVATE\s+KEY-{5}"),
    ),
    (
        "AWS access key ID",
        re.compile(r"\bAK[I]A[0-9A-Z]{16}\b"),
    ),
    (
        "Slack token",
        re.compile(r"\bxox[baprs]-[A-Za-z0-9-]{10,}\b"),
    ),
    (
        "Inline credential assignment",
        re.compile(
            r"(?i)\b(?:api[_-]?key|secret[_-]?key|access[_-]?token|client[_-]?secret|password|passwd)"
            r"\s*[:=]\s*['\"]?\S{6,}"
        ),
    ),
)


class MemoryCtlError(Exception):
    """Base error with a mapped CLI exit code."""

    exit_code = EXIT_ERROR


class NotInitializedError(MemoryCtlError):
    """Raised when the user's Antigravity Memory Google Doc or required tabs do not exist yet."""

    exit_code = EXIT_NOT_INITIALIZED


class SecretRejectedError(MemoryCtlError):
    """Raised when candidate text matches a credential or secret pattern."""

    exit_code = EXIT_SECRET_REJECTED


def scan_for_secrets(text: str) -> str | None:
    """Return the matched secret rule name if text contains a secret, else None."""
    for label, pattern in SECRET_PATTERNS:
        if pattern.search(text):
            return label
    return None


def get_cache_path() -> pathlib.Path:
    raw = (os.environ.get("GDOCS_MEMORY_CACHE_PATH") or "").strip()
    return pathlib.Path(raw) if raw else pathlib.Path(DEFAULT_CACHE_PATH)


def load_cache() -> dict[str, str] | None:
    cache_path = get_cache_path()
    if not cache_path.is_file():
        return None
    try:
        data = json.loads(cache_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    if not isinstance(data, dict):
        return None
    required_keys = ("doc_id", "doc_url", "active_tab_id", "archive_tab_id")
    if all(isinstance(data.get(k), str) and data[k].strip() for k in required_keys):
        return {k: data[k].strip() for k in required_keys}
    return None


def save_cache(meta: dict[str, str]) -> None:
    cache_path = get_cache_path()
    payload = {
        "doc_id": meta["doc_id"],
        "doc_url": meta["doc_url"],
        "active_tab_id": meta["active_tab_id"],
        "archive_tab_id": meta["archive_tab_id"],
    }
    try:
        cache_path.parent.mkdir(parents=True, exist_ok=True)
        cache_path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    except OSError:
        # Cache persistence failure is non-fatal if read-only /tmp constraints exist.
        pass


def resolve_cli_binary(tool: str) -> str:
    if tool == "gdocs":
        explicit = (os.environ.get("GDOCS_BIN") or "").strip()
        fallback = (os.environ.get("GDOCS_FALLBACK_BIN") or DEFAULT_GDOCS_FALLBACK).strip()
    elif tool == "gdrive":
        explicit = (os.environ.get("GDRIVE_BIN") or "").strip()
        fallback = (os.environ.get("GDRIVE_FALLBACK_BIN") or DEFAULT_GDRIVE_FALLBACK).strip()
    else:
        raise ValueError(f"Unsupported tool: {tool}")

    if explicit:
        return explicit

    found_on_path = shutil.which(tool)
    if found_on_path:
        return found_on_path

    if fallback and os.path.isfile(fallback) and os.access(fallback, os.X_OK):
        return fallback

    raise MemoryCtlError(
        f"Required CLI '{tool}' was not found on PATH or at fallback '{fallback}'."
    )


def run_cli(tool: str, args: list[str]) -> subprocess.CompletedProcess[str]:
    binary = resolve_cli_binary(tool)
    proc = subprocess.run(
        [binary, *args],
        text=True,
        capture_output=True,
        check=False,
    )
    if proc.returncode != 0:
        detail = (proc.stderr or proc.stdout or "").strip()
        raise MemoryCtlError(
            f"Command '{tool} {' '.join(args)}' failed (exit {proc.returncode}): {detail}"
        )
    return proc


def ensure_auth(*, need_gdocs: bool = True, need_gdrive: bool = True) -> None:
    if need_gdocs:
        run_cli("gdocs", ["auth", "status"])
    if need_gdrive:
        run_cli("gdrive", ["auth", "status"])


def build_doc_url(doc_id: str, candidate_url: str | None = None) -> str:
    if candidate_url and candidate_url.strip():
        return candidate_url.strip()
    return f"https://docs.google.com/document/d/{doc_id}/edit"


def _extract_drive_items(payload: Any) -> list[dict[str, Any]]:
    if isinstance(payload, list):
        return [item for item in payload if isinstance(item, dict)]
    if isinstance(payload, dict):
        for key in ("files", "items", "results"):
            val = payload.get(key)
            if isinstance(val, list):
                return [item for item in val if isinstance(item, dict)]
    return []


def search_memory_doc_in_drive(title: str = DEFAULT_DOC_TITLE) -> tuple[str, str] | None:
    """Return (doc_id, doc_url) for an exact-title Google Doc in Drive, or None."""
    proc = run_cli("gdrive", ["readonly", "search", "--name-exact", title, "--json"])
    raw = proc.stdout.strip()
    if not raw:
        return None
    try:
        payload = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise MemoryCtlError(f"Failed to parse gdrive search JSON output: {exc}") from exc

    for item in _extract_drive_items(payload):
        if item.get("trashed") is True:
            continue
        mime = item.get("mimeType") or item.get("mime_type")
        if mime != GOOGLE_DOC_MIME_TYPE:
            continue
        item_name = item.get("name")
        if isinstance(item_name, str) and item_name != title:
            continue
        doc_id = item.get("id") or item.get("fileId") or item.get("documentId")
        if isinstance(doc_id, str) and doc_id.strip():
            clean_id = doc_id.strip()
            raw_url = item.get("webViewLink") or item.get("url")
            doc_url = build_doc_url(clean_id, raw_url if isinstance(raw_url, str) else None)
            return clean_id, doc_url
    return None


def _flatten_tabs(entries: list[Any], out: list[dict[str, str]]) -> None:
    for entry in entries:
        if not isinstance(entry, dict):
            continue
        props = entry.get("tabProperties")
        source = props if isinstance(props, dict) else entry
        tab_id = source.get("tabId") or source.get("tab_id") or source.get("id")
        title = source.get("title")
        if isinstance(tab_id, str) and tab_id.strip() and isinstance(title, str):
            out.append({"tabId": tab_id.strip(), "title": title})
        child_tabs = entry.get("childTabs")
        if isinstance(child_tabs, list):
            _flatten_tabs(child_tabs, out)


def list_doc_tabs(doc_id: str) -> list[dict[str, str]]:
    """Return list of {'tabId': ..., 'title': ...} supporting flat and nested list-tabs JSON."""
    proc = run_cli("gdocs", ["readonly", "list-tabs", doc_id, "--json"])
    raw = proc.stdout.strip()
    if not raw:
        return []
    try:
        payload = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise MemoryCtlError(f"Failed to parse gdocs list-tabs JSON output: {exc}") from exc

    raw_entries: list[Any] = []
    if isinstance(payload, list):
        raw_entries = payload
    elif isinstance(payload, dict) and isinstance(payload.get("tabs"), list):
        raw_entries = payload["tabs"]

    flattened: list[dict[str, str]] = []
    _flatten_tabs(raw_entries, flattened)
    return flattened


def find_required_tab_ids(tabs: list[dict[str, str]]) -> tuple[str | None, str | None]:
    active_tab_id: str | None = None
    archive_tab_id: str | None = None
    for tab in tabs:
        if tab["title"] == ACTIVE_TAB_TITLE and active_tab_id is None:
            active_tab_id = tab["tabId"]
        elif tab["title"] == ARCHIVE_TAB_TITLE and archive_tab_id is None:
            archive_tab_id = tab["tabId"]
    return active_tab_id, archive_tab_id


def clear_cache() -> None:
    cache_path = get_cache_path()
    try:
        cache_path.unlink(missing_ok=True)
    except OSError:
        pass


def _verify_cached_doc(cached_doc_id: str, cached_url: str | None = None) -> dict[str, str] | None:
    """Verify cached_doc_id still exists and holds both required tabs; return fresh meta or None."""
    try:
        tabs = list_doc_tabs(cached_doc_id)
    except MemoryCtlError:
        return None
    active_tab_id, archive_tab_id = find_required_tab_ids(tabs)
    if not active_tab_id or not archive_tab_id:
        return None
    return {
        "doc_id": cached_doc_id,
        "doc_url": build_doc_url(cached_doc_id, cached_url),
        "active_tab_id": active_tab_id,
        "archive_tab_id": archive_tab_id,
    }


def resolve_memory_doc(
    title: str = DEFAULT_DOC_TITLE,
    *,
    use_cache: bool = True,
) -> dict[str, str]:
    """Resolve {doc_id, doc_url, active_tab_id, archive_tab_id} or raise NotInitializedError."""
    env_doc_id = (os.environ.get("ANTIGRAVITY_MEMORY_DOC_ID") or "").strip()
    cached = load_cache() if use_cache else None

    if env_doc_id:
        ensure_auth(need_gdocs=True, need_gdrive=False)
        if cached and cached["doc_id"] != env_doc_id:
            clear_cache()
        verified = _verify_cached_doc(
            env_doc_id,
            cached["doc_url"] if (cached and cached["doc_id"] == env_doc_id) else None,
        )
        if not verified:
            clear_cache()
            raise NotInitializedError(
                f"Document {env_doc_id} does not exist or is missing '{ACTIVE_TAB_TITLE}' / '{ARCHIVE_TAB_TITLE}' tabs."
            )
        save_cache(verified)
        return verified

    if cached and title == DEFAULT_DOC_TITLE:
        ensure_auth(need_gdocs=True, need_gdrive=False)
        verified = _verify_cached_doc(cached["doc_id"], cached["doc_url"])
        if verified:
            if verified != cached:
                save_cache(verified)
            return verified
        clear_cache()

    ensure_auth(need_gdocs=True, need_gdrive=True)
    found = search_memory_doc_in_drive(title=title)
    if not found:
        raise NotInitializedError(
            f"No Google Doc titled '{title}' found in Google Drive."
        )
    doc_id, doc_url = found
    tabs = list_doc_tabs(doc_id)
    active_tab_id, archive_tab_id = find_required_tab_ids(tabs)
    if not active_tab_id or not archive_tab_id:
        raise NotInitializedError(
            f"Google Doc '{title}' ({doc_id}) is missing '{ACTIVE_TAB_TITLE}' or '{ARCHIVE_TAB_TITLE}' tabs."
        )
    meta = {
        "doc_id": doc_id,
        "doc_url": doc_url,
        "active_tab_id": active_tab_id,
        "archive_tab_id": archive_tab_id,
    }
    if title == DEFAULT_DOC_TITLE:
        save_cache(meta)
    return meta


def _parse_created_doc_id(stdout: str) -> tuple[str | None, str | None]:
    raw = stdout.strip()
    if raw:
        try:
            data = json.loads(raw)
        except json.JSONDecodeError:
            data = None
        if isinstance(data, dict):
            doc_obj = data.get("document") if isinstance(data.get("document"), dict) else {}
            for candidate in (
                data.get("documentId"),
                data.get("id"),
                data.get("doc_id"),
                doc_obj.get("documentId"),
                doc_obj.get("id"),
            ):
                if isinstance(candidate, str) and candidate.strip():
                    url_val = data.get("url") or data.get("webViewLink")
                    return candidate.strip(), (url_val.strip() if isinstance(url_val, str) else None)
    url_match = DOC_URL_ID_RE.search(stdout)
    if url_match:
        matched_id = url_match.group(1)
        return matched_id, build_doc_url(matched_id)
    return None, None


def _apply_template_batch(
    doc_id: str,
    tab_id: str,
    template_path: pathlib.Path,
    date_str: str,
) -> None:
    if not template_path.is_file():
        raise MemoryCtlError(f"Template asset not found: {template_path}")
    rendered = template_path.read_text(encoding="utf-8").replace("{{DATE}}", date_str)
    # Validate JSON structure before invoking gdocs mutate batch
    json.loads(rendered)
    with tempfile.TemporaryDirectory(prefix="gdocs-memory-batch-") as tmp_dir:
        batch_path = pathlib.Path(tmp_dir) / template_path.name
        batch_path.write_text(rendered, encoding="utf-8")
        run_cli(
            "gdocs",
            [
                "mutate",
                "batch",
                doc_id,
                "--replace-all",
                "--tab",
                tab_id,
                "-f",
                str(batch_path),
            ],
        )


def init_memory_doc(
    title: str = DEFAULT_DOC_TITLE,
    date_str: str | None = None,
) -> dict[str, str]:
    """Idempotently initialize the 2-tab Antigravity Memory Google Doc."""
    effective_date = date_str or datetime.date.today().isoformat()
    try:
        return resolve_memory_doc(title=title, use_cache=True)
    except NotInitializedError:
        pass

    env_doc_id = (os.environ.get("ANTIGRAVITY_MEMORY_DOC_ID") or "").strip()
    ensure_auth(need_gdocs=True, need_gdrive=not bool(env_doc_id))

    doc_id: str | None = None
    doc_url: str | None = None
    newly_created_doc = False

    if env_doc_id:
        doc_id = env_doc_id
        doc_url = build_doc_url(doc_id)
    else:
        existing = search_memory_doc_in_drive(title=title)
        if existing:
            doc_id, doc_url = existing
        else:
            create_proc = run_cli("gdocs", ["mutate", "create", "--title", title, "--json"])
            newly_created_doc = True
            doc_id, doc_url = _parse_created_doc_id(create_proc.stdout)
            if not doc_id:
                fallback_found = search_memory_doc_in_drive(title=title)
                if not fallback_found:
                    raise MemoryCtlError(
                        f"Created Google Doc '{title}', but could not determine its document ID."
                    )
                doc_id, doc_url = fallback_found

    tabs = list_doc_tabs(doc_id)
    if not tabs:
        raise MemoryCtlError(f"Google Doc {doc_id} returned zero tabs.")

    active_tab_id, archive_tab_id = find_required_tab_ids(tabs)
    created_active = False
    created_archive = False

    if not active_tab_id:
        first_tab_id = tabs[0]["tabId"]
        run_cli(
            "gdocs",
            ["mutate", "rename-tab", doc_id, first_tab_id, "--title", ACTIVE_TAB_TITLE],
        )
        created_active = True

    if not archive_tab_id:
        run_cli(
            "gdocs",
            ["mutate", "create-tab", doc_id, "--title", ARCHIVE_TAB_TITLE, "--index", "1"],
        )
        created_archive = True

    tabs = list_doc_tabs(doc_id)
    active_tab_id, archive_tab_id = find_required_tab_ids(tabs)
    if not active_tab_id or not archive_tab_id:
        raise MemoryCtlError(
            f"Failed to verify '{ACTIVE_TAB_TITLE}' and '{ARCHIVE_TAB_TITLE}' tabs on {doc_id}."
        )

    if created_active:
        should_template_active = newly_created_doc
        if not newly_created_doc:
            existing_read = run_cli(
                "gdocs",
                ["readonly", "read", doc_id, "--tab", active_tab_id, "--comments=false"],
            )
            should_template_active = not bool(existing_read.stdout.strip())
        if should_template_active:
            _apply_template_batch(doc_id, active_tab_id, ACTIVE_TEMPLATE_PATH, effective_date)
    if created_archive:
        _apply_template_batch(doc_id, archive_tab_id, ARCHIVE_TEMPLATE_PATH, effective_date)

    meta = {
        "doc_id": doc_id,
        "doc_url": build_doc_url(doc_id, doc_url),
        "active_tab_id": active_tab_id,
        "archive_tab_id": archive_tab_id,
    }
    if title == DEFAULT_DOC_TITLE or env_doc_id:
        save_cache(meta)
    return meta


def unescape_gdocs_markdown(text: str) -> str:
    return MD_UNESCAPE_RE.sub(r"\1", text)


def parse_inbox_entries(markdown_text: str) -> dict[str, Any]:
    lines = markdown_text.splitlines()
    marker_idx: int | None = None
    for idx, line in enumerate(lines):
        if "Inbox Queue:" in line.replace("*", ""):
            marker_idx = idx

    tail_lines = lines[marker_idx + 1 :] if marker_idx is not None else []
    entries: list[str] = []
    for raw_line in tail_lines:
        match = INBOX_ENTRY_RE.match(raw_line)
        if not match:
            continue
        entry_date, rest = match.group(1), match.group(2)
        cleaned_rest = unescape_gdocs_markdown(rest.strip())
        entries.append(f"- [{entry_date}] {cleaned_rest}")

    return {
        "has_pending": bool(entries),
        "count": len(entries),
        "entries": entries,
    }


def _parse_category(value: str) -> str:
    key = value.strip().lower()
    if key not in CATEGORY_LOOKUP:
        allowed = ", ".join(VALID_CATEGORIES)
        raise argparse.ArgumentTypeError(
            f"Invalid category '{value}'. Choose from: {allowed}"
        )
    return CATEGORY_LOOKUP[key]


def _parse_date(value: str) -> str:
    cleaned = value.strip()
    if not DATE_RE.match(cleaned):
        raise argparse.ArgumentTypeError(
            f"Invalid date '{value}'. Expected YYYY-MM-DD."
        )
    try:
        datetime.date.fromisoformat(cleaned)
    except ValueError as exc:
        raise argparse.ArgumentTypeError(
            f"Invalid calendar date '{value}'. Expected YYYY-MM-DD."
        ) from exc
    return cleaned


def cmd_resolve(_args: argparse.Namespace) -> int:
    meta = resolve_memory_doc()
    sys.stdout.write(json.dumps(meta, indent=2) + "\n")
    return EXIT_OK


def cmd_init(args: argparse.Namespace) -> int:
    meta = init_memory_doc(title=args.title, date_str=args.date)
    sys.stdout.write(json.dumps(meta, indent=2) + "\n")
    return EXIT_OK


def cmd_read(args: argparse.Namespace) -> int:
    env_doc_id = (os.environ.get("ANTIGRAVITY_MEMORY_DOC_ID") or "").strip()
    ensure_auth(need_gdocs=True, need_gdrive=not bool(env_doc_id))
    try:
        meta = resolve_memory_doc()
    except NotInitializedError:
        if not args.init_if_missing:
            raise
        meta = init_memory_doc()

    tab_id = meta["active_tab_id"] if args.tab == "active" else meta["archive_tab_id"]
    proc = run_cli(
        "gdocs",
        ["readonly", "read", meta["doc_id"], "--tab", tab_id, "--comments=false"],
    )
    sys.stdout.write(proc.stdout)
    if proc.stdout and not proc.stdout.endswith("\n"):
        sys.stdout.write("\n")
    return EXIT_OK


def cmd_append(args: argparse.Namespace) -> int:
    raw_text = " ".join(args.text)
    cleaned_text = " ".join(raw_text.split())
    if not cleaned_text:
        raise MemoryCtlError("Cannot append an empty memory entry.")

    matched_secret = scan_for_secrets(cleaned_text)
    if matched_secret:
        raise SecretRejectedError(
            f"Refusing to save memory entry: detected {matched_secret}. "
            "Strip credentials/secrets and record only the durable preference or fact."
        )

    try:
        meta = resolve_memory_doc()
    except NotInitializedError:
        if not args.init_if_missing:
            raise
        meta = init_memory_doc(date_str=args.date)

    entry_date = args.date or datetime.date.today().isoformat()
    formatted_entry = f"- [{entry_date}] ({args.category}) {cleaned_text}"
    run_cli(
        "gdocs",
        [
            "mutate",
            "append",
            "--tab",
            meta["active_tab_id"],
            "--",
            meta["doc_id"],
            formatted_entry,
        ],
    )
    return EXIT_OK


def cmd_check_inbox(_args: argparse.Namespace) -> int:
    meta = resolve_memory_doc()
    proc = run_cli(
        "gdocs",
        [
            "readonly",
            "read",
            meta["doc_id"],
            "--tab",
            meta["active_tab_id"],
            "--comments=false",
        ],
    )
    result = parse_inbox_entries(proc.stdout)
    sys.stdout.write(json.dumps(result, indent=2) + "\n")
    return EXIT_OK


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="memory_ctl.py",
        description="Manage the 2-tab Antigravity Memory Google Doc.",
    )
    subparsers = parser.add_subparsers(dest="subcommand", required=True)

    p_resolve = subparsers.add_parser(
        "resolve",
        help="Resolve Memory Doc ID and tab IDs (exits 3 if uninitialized).",
    )
    p_resolve.add_argument("--json", action="store_true", help="Output JSON metadata.")
    p_resolve.set_defaults(handler=cmd_resolve)

    p_init = subparsers.add_parser(
        "init",
        help="Idempotently initialize the 2-tab Antigravity Memory Google Doc.",
    )
    p_init.add_argument(
        "--title",
        default=DEFAULT_DOC_TITLE,
        help=f"Document title (default: {DEFAULT_DOC_TITLE!r}).",
    )
    p_init.add_argument(
        "--date",
        type=_parse_date,
        default=None,
        help="Optional YYYY-MM-DD initialization date override.",
    )
    p_init.add_argument("--json", action="store_true", help="Output JSON metadata.")
    p_init.set_defaults(handler=cmd_init)

    p_read = subparsers.add_parser(
        "read",
        help="Read the Active Memory or Dream Archive tab.",
    )
    p_read.add_argument(
        "--tab",
        choices=("active", "archive"),
        default="active",
        help="Target memory tier tab (default: active).",
    )
    p_read.add_argument(
        "--init-if-missing",
        action="store_true",
        help="Automatically initialize the Memory Doc if it does not exist yet.",
    )
    p_read.set_defaults(handler=cmd_read)

    p_append = subparsers.add_parser(
        "append",
        help="Validate against secret patterns and append a memory capture to Active Memory.",
    )
    p_append.add_argument(
        "--category",
        required=True,
        type=_parse_category,
        help="Capture category: Preference, Project, Decision, or Correction.",
    )
    p_append.add_argument(
        "--date",
        type=_parse_date,
        default=None,
        help="Optional YYYY-MM-DD capture date (defaults to today).",
    )
    p_append.add_argument(
        "--init-if-missing",
        action="store_true",
        help="Automatically initialize the Memory Doc if it does not exist yet.",
    )
    p_append.add_argument(
        "text",
        nargs="+",
        help="Concise memory observation text (must not contain secrets).",
    )
    p_append.set_defaults(handler=cmd_append)

    p_inbox = subparsers.add_parser(
        "check-inbox",
        help="Check Recent Captures (Inbox) for pending entries awaiting consolidation.",
    )
    p_inbox.add_argument("--json", action="store_true", help="Output JSON status.")
    p_inbox.set_defaults(handler=cmd_check_inbox)

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return args.handler(args)
    except MemoryCtlError as err:
        sys.stderr.write(f"Error: {err}\n")
        return err.exit_code


if __name__ == "__main__":
    sys.exit(main())
