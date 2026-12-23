import json
import os
import pathlib
import stat
import subprocess
import sys
import tempfile
import textwrap
import unittest

REPO_ROOT = pathlib.Path(__file__).resolve().parent.parent
MEMORY_CTL_PATH = REPO_ROOT / "skills" / "user-memory" / "scripts" / "memory_ctl.py"

SHIM_COMMON = textwrap.dedent(
    """\
    import json
    import os
    import pathlib
    import sys

    STATE_PATH = pathlib.Path(os.environ["MOCK_GDOCS_STATE_PATH"])
    CALLS_PATH = pathlib.Path(os.environ["MOCK_GDOCS_CALLS_PATH"])


    def record_call(tool: str, argv: list[str]) -> None:
        with CALLS_PATH.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps({"tool": tool, "argv": argv}) + "\\n")


    def load_state() -> dict:
        return json.loads(STATE_PATH.read_text(encoding="utf-8"))


    def save_state(state: dict) -> None:
        STATE_PATH.write_text(json.dumps(state, indent=2), encoding="utf-8")
    """
)

FAKE_GDRIVE_SCRIPT = (
    "#!" + sys.executable + "\n"
    + SHIM_COMMON
    + textwrap.dedent(
        """\
        def parse_cobra_args(argv: list[str], value_flags: set[str], bool_flags: set[str]):
            flags = {}
            positionals = []
            idx = 0
            after_double_dash = False
            while idx < len(argv):
                arg = argv[idx]
                if not after_double_dash and arg == "--":
                    after_double_dash = True
                    idx += 1
                    continue
                if not after_double_dash and arg.startswith("-"):
                    if "=" in arg:
                        flag_name, flag_val = arg.split("=", 1)
                        if flag_name in value_flags or flag_name in bool_flags:
                            flags[flag_name] = flag_val
                            idx += 1
                            continue
                    if arg in bool_flags:
                        flags[arg] = True
                        idx += 1
                        continue
                    if arg in value_flags:
                        if idx + 1 >= len(argv):
                            sys.stderr.write(f"Error: flag needs an argument: {arg}\\n")
                            sys.exit(1)
                        flags[arg] = argv[idx + 1]
                        idx += 2
                        continue
                    sys.stderr.write(f"Error: unknown flag: {arg}\\n")
                    sys.exit(1)
                positionals.append(arg)
                idx += 1
            return flags, positionals


        def main() -> None:
            argv = sys.argv[1:]
            record_call("gdrive", argv)
            state = load_state()

            if argv[:2] == ["auth", "status"]:
                if not state.get("auth_ok", True):
                    sys.stderr.write("Not logged in\\n")
                    sys.exit(1)
                sys.stdout.write("Logged in as user@example.com\\n")
                sys.exit(0)

            if not state.get("auth_ok", True):
                sys.stderr.write("Error: not authenticated\\n")
                sys.exit(1)

            if argv[:2] == ["readonly", "search"]:
                flags, _ = parse_cobra_args(
                    argv[2:],
                    value_flags={"--name-exact", "--name-contains", "--type", "--max"},
                    bool_flags={"--json", "--include-trashed"},
                )
                exact_name = flags.get("--name-exact")
                include_trashed = bool(flags.get("--include-trashed", False))
                matches = []
                for item in state.get("files", []):
                    if not include_trashed and item.get("trashed", False):
                        continue
                    if exact_name is not None and item.get("name") != exact_name:
                        continue
                    matches.append(
                        {
                            "id": item["id"],
                            "name": item["name"],
                            "mimeType": item["mimeType"],
                            "webViewLink": item.get(
                                "webViewLink",
                                f"https://docs.google.com/document/d/{item['id']}/edit",
                            ),
                        }
                    )
                shape = state.get("search_shape", "list")
                if shape == "wrapped":
                    sys.stdout.write(json.dumps({"files": matches}) + "\\n")
                else:
                    sys.stdout.write(json.dumps(matches) + "\\n")
                sys.exit(0)

            sys.stderr.write(f"Unsupported fake gdrive command: {argv!r}\\n")
            sys.exit(1)


        if __name__ == "__main__":
            main()
        """
    )
)

FAKE_GDOCS_SCRIPT = (
    "#!" + sys.executable + "\n"
    + SHIM_COMMON
    + textwrap.dedent(
        """\
        def parse_cobra_args(argv: list[str], value_flags: set[str], bool_flags: set[str]):
            flags = {}
            positionals = []
            idx = 0
            after_double_dash = False
            while idx < len(argv):
                arg = argv[idx]
                if not after_double_dash and arg == "--":
                    after_double_dash = True
                    idx += 1
                    continue
                if not after_double_dash and arg.startswith("-"):
                    if "=" in arg:
                        flag_name, flag_val = arg.split("=", 1)
                        if flag_name in value_flags or flag_name in bool_flags:
                            flags[flag_name] = flag_val
                            idx += 1
                            continue
                    if arg in bool_flags:
                        flags[arg] = True
                        idx += 1
                        continue
                    if arg in value_flags:
                        if idx + 1 >= len(argv):
                            sys.stderr.write(f"Error: flag needs an argument: {arg}\\n")
                            sys.exit(1)
                        flags[arg] = argv[idx + 1]
                        idx += 2
                        continue
                    sys.stderr.write(f"Error: unknown flag: {arg}\\n")
                    sys.exit(1)
                positionals.append(arg)
                idx += 1
            return flags, positionals


        def find_doc(state: dict, doc_id: str) -> dict:
            for item in state.get("files", []):
                if (
                    item.get("id") == doc_id
                    and item.get("mimeType") == "application/vnd.google-apps.document"
                ):
                    return item
            sys.stderr.write(f"Error: document not found: {doc_id}\\n")
            sys.exit(1)


        def find_tab(doc: dict, tab_id: str | None) -> dict:
            tabs = doc.get("tabs", [])
            if not tabs:
                sys.stderr.write("Error: document has no tabs\\n")
                sys.exit(1)
            if not tab_id:
                return tabs[0]
            for tab in tabs:
                if tab["tabId"] == tab_id:
                    return tab
            sys.stderr.write(f"Error: tab not found: {tab_id}\\n")
            sys.exit(1)


        def render_batch_ops(ops: list[dict]) -> str:
            lines = []
            for op in ops:
                kind = op.get("op")
                if kind == "heading":
                    level = int(str(op.get("level", "1")))
                    lines.append("#" * level + " " + op.get("text", ""))
                elif kind == "rich-text":
                    runs = op.get("runs", [])
                    rendered_runs = []
                    for run in runs:
                        txt = run.get("text", "")
                        if run.get("bold") and txt:
                            rendered_runs.append(f"**{txt}**")
                        else:
                            rendered_runs.append(txt)
                    lines.append("".join(rendered_runs))
                elif kind == "horizontal-rule":
                    lines.append("---")
                elif kind == "bullet-list":
                    for item in op.get("items", []):
                        lines.append(f"* {item}")
                elif kind == "insert-table":
                    for row in op.get("table_data", []):
                        lines.append("| " + " | ".join(str(c) for c in row) + " |")
                elif kind == "append":
                    lines.append(op.get("text", ""))
            return "\\n\\n".join(lines) + "\\n"


        def escape_appended_line_as_gdocs_md(text: str) -> str:
            escaped = text
            if escaped.startswith("- "):
                escaped = "\\\\- " + escaped[2:]
            escaped = escaped.replace("[", "\\\\[").replace("]", "\\\\]")
            return escaped


        def main() -> None:
            argv = sys.argv[1:]
            record_call("gdocs", argv)
            state = load_state()

            if argv[:2] == ["auth", "status"]:
                if not state.get("auth_ok", True):
                    sys.stderr.write("Not logged in\\n")
                    sys.exit(1)
                sys.stdout.write("Logged in as user@example.com\\n")
                sys.exit(0)

            if not state.get("auth_ok", True):
                sys.stderr.write("Error: not authenticated\\n")
                sys.exit(1)

            if argv[:2] == ["mutate", "create"]:
                flags, _ = parse_cobra_args(
                    argv[2:],
                    value_flags={"--title", "--folder", "-f", "--file"},
                    bool_flags={"--json", "--pageless", "--markdown"},
                )
                title = flags.get("--title", "Untitled")
                seq = int(state.get("next_doc_seq", 1))
                state["next_doc_seq"] = seq + 1
                doc_id = f"1MOCK_DOC_ID_{seq:031d}"
                doc_entry = {
                    "id": doc_id,
                    "name": title,
                    "mimeType": "application/vnd.google-apps.document",
                    "trashed": False,
                    "webViewLink": f"https://docs.google.com/document/d/{doc_id}/edit",
                    "tabs": [
                        {
                            "tabId": "t.0",
                            "title": "Tab 1",
                            "index": 0,
                            "content": "",
                        }
                    ],
                }
                state.setdefault("files", []).append(doc_entry)
                save_state(state)

                id_field = state.get("create_id_field", "documentId")
                if flags.get("--json"):
                    if id_field == "none":
                        payload = {"title": title}
                    else:
                        payload = {
                            id_field: doc_id,
                            "title": title,
                            "url": doc_entry["webViewLink"],
                        }
                    sys.stdout.write(json.dumps(payload) + "\\n")
                else:
                    sys.stdout.write(
                        f"Created document: {title}\\nLink: {doc_entry['webViewLink']}\\n"
                    )
                sys.exit(0)

            if argv[:2] == ["readonly", "list-tabs"]:
                flags, pos = parse_cobra_args(
                    argv[2:],
                    value_flags={"--resource-key"},
                    bool_flags={"--json"},
                )
                if len(pos) != 1:
                    sys.stderr.write("Error: list-tabs expects [docID]\\n")
                    sys.exit(1)
                doc = find_doc(state, pos[0])
                tabs = doc.get("tabs", [])
                shape = state.get("list_tabs_shape", "flat")
                if shape == "nested":
                    payload = {
                        "tabs": [
                            {
                                "tabProperties": {
                                    "tabId": t["tabId"],
                                    "title": t["title"],
                                    "index": t.get("index", idx),
                                }
                            }
                            for idx, t in enumerate(tabs)
                        ]
                    }
                else:
                    payload = [
                        {
                            "tabId": t["tabId"],
                            "title": t["title"],
                            "index": t.get("index", idx),
                        }
                        for idx, t in enumerate(tabs)
                    ]
                sys.stdout.write(json.dumps(payload) + "\\n")
                sys.exit(0)

            if argv[:2] == ["mutate", "rename-tab"]:
                flags, pos = parse_cobra_args(
                    argv[2:],
                    value_flags={"--title", "--emoji", "--icon-emoji"},
                    bool_flags={"--json"},
                )
                if len(pos) < 2:
                    sys.stderr.write("Error: rename-tab expects [docID] [tabID]\\n")
                    sys.exit(1)
                new_title = flags.get("--title") or (pos[2] if len(pos) >= 3 else None)
                if not new_title:
                    sys.stderr.write("Error: rename-tab missing new title\\n")
                    sys.exit(1)
                doc = find_doc(state, pos[0])
                tab = find_tab(doc, pos[1])
                tab["title"] = new_title
                save_state(state)
                sys.stdout.write(json.dumps({"tabId": tab["tabId"], "title": new_title}) + "\\n")
                sys.exit(0)

            if argv[:2] == ["mutate", "create-tab"]:
                flags, pos = parse_cobra_args(
                    argv[2:],
                    value_flags={"--title", "--index", "--parent", "--emoji"},
                    bool_flags={"--json"},
                )
                if len(pos) != 1:
                    sys.stderr.write("Error: create-tab expects [docID]\\n")
                    sys.exit(1)
                doc = find_doc(state, pos[0])
                seq = int(state.get("next_tab_seq", 1))
                state["next_tab_seq"] = seq + 1
                new_tab_id = f"t.mocktab{seq:04d}"
                title = flags.get("--title", "Untitled")
                index = int(flags["--index"]) if "--index" in flags else len(doc["tabs"])
                new_tab = {
                    "tabId": new_tab_id,
                    "title": title,
                    "index": index,
                    "content": "",
                }
                doc["tabs"].insert(index, new_tab)
                for idx, tab in enumerate(doc["tabs"]):
                    tab["index"] = idx
                save_state(state)
                sys.stdout.write(json.dumps({"tabId": new_tab_id, "title": title}) + "\\n")
                sys.exit(0)

            if argv[:2] == ["mutate", "batch"]:
                flags, pos = parse_cobra_args(
                    argv[2:],
                    value_flags={"-f", "--file", "--tab", "--after", "--before", "--index"},
                    bool_flags={"--replace-all", "--json", "--after-inside"},
                )
                if len(pos) != 1:
                    sys.stderr.write("Error: batch expects [docID]\\n")
                    sys.exit(1)
                batch_file = flags.get("-f") or flags.get("--file")
                if not batch_file:
                    sys.stderr.write("Error: batch requires -f/--file\\n")
                    sys.exit(1)
                raw = pathlib.Path(batch_file).read_text(encoding="utf-8")
                if "{{DATE}}" in raw:
                    sys.stderr.write("Error: unreplaced {{DATE}} placeholder in batch JSON\\n")
                    sys.exit(1)
                ops = json.loads(raw)
                doc = find_doc(state, pos[0])
                tab = find_tab(doc, flags.get("--tab"))
                rendered = render_batch_ops(ops)
                if flags.get("--replace-all"):
                    tab["content"] = rendered
                else:
                    tab["content"] = tab.get("content", "") + "\\n" + rendered
                save_state(state)
                sys.stdout.write(json.dumps({"status": "ok"}) + "\\n")
                sys.exit(0)

            if argv[:2] == ["mutate", "append"]:
                flags, pos = parse_cobra_args(
                    argv[2:],
                    value_flags={"--tab", "--resource-key"},
                    bool_flags={"--json"},
                )
                if len(pos) != 2:
                    sys.stderr.write(f"Error: append expects [docID] [text], got {pos!r}\\n")
                    sys.exit(1)
                doc = find_doc(state, pos[0])
                tab = find_tab(doc, flags.get("--tab"))
                escaped_line = escape_appended_line_as_gdocs_md(pos[1])
                existing = tab.get("content", "").rstrip("\\n")
                tab["content"] = (existing + "\\n\\n" + escaped_line + "\\n").lstrip("\\n")
                save_state(state)
                sys.stdout.write("Appended text.\\n")
                sys.exit(0)

            if argv[:2] == ["readonly", "read"]:
                flags, pos = parse_cobra_args(
                    argv[2:],
                    value_flags={"--tab", "--resource-key", "--comments", "--markdown"},
                    bool_flags={"--json"},
                )
                if len(pos) != 1:
                    sys.stderr.write("Error: read expects [docID]\\n")
                    sys.exit(1)
                doc = find_doc(state, pos[0])
                tab = find_tab(doc, flags.get("--tab"))
                sys.stdout.write(tab.get("content", ""))
                sys.exit(0)

            sys.stderr.write(f"Unsupported fake gdocs command: {argv!r}\\n")
            sys.exit(1)


        if __name__ == "__main__":
            main()
        """
    )
)


class MemoryCtlTestCase(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp_path = pathlib.Path(self._tmp.name)
        self.bin_dir = self.tmp_path / "bin"
        self.bin_dir.mkdir(parents=True, exist_ok=True)

        self.state_path = self.tmp_path / "state.json"
        self.calls_path = self.tmp_path / "calls.jsonl"
        self.cache_path = self.tmp_path / "memory-cache.json"

        self.write_state(
            {
                "auth_ok": True,
                "list_tabs_shape": "flat",
                "create_id_field": "documentId",
                "search_shape": "list",
                "files": [],
            }
        )
        self.calls_path.write_text("", encoding="utf-8")

        self._write_executable(self.bin_dir / "gdocs", FAKE_GDOCS_SCRIPT)
        self._write_executable(self.bin_dir / "gdrive", FAKE_GDRIVE_SCRIPT)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    @staticmethod
    def _write_executable(path: pathlib.Path, content: str) -> None:
        path.write_text(content, encoding="utf-8")
        path.chmod(path.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)

    def write_state(self, state: dict) -> None:
        self.state_path.write_text(json.dumps(state, indent=2), encoding="utf-8")

    def read_state(self) -> dict:
        return json.loads(self.state_path.read_text(encoding="utf-8"))

    def read_calls(self) -> list[dict]:
        lines = [
            line.strip()
            for line in self.calls_path.read_text(encoding="utf-8").splitlines()
            if line.strip()
        ]
        return [json.loads(line) for line in lines]

    def clear_calls(self) -> None:
        self.calls_path.write_text("", encoding="utf-8")

    def build_env(self, extra_env: dict[str, str | None] | None = None, include_bin_on_path: bool = True) -> dict[str, str]:
        env = os.environ.copy()
        env.pop("ANTIGRAVITY_MEMORY_DOC_ID", None)
        env.pop("GDOCS_BIN", None)
        env.pop("GDRIVE_BIN", None)

        # Strip any real /opt/antigravity/bin from PATH during tests so live CLIs can never be touched.
        clean_path_parts = [
            p
            for p in env.get("PATH", "").split(os.pathsep)
            if p and "/opt/antigravity" not in p
        ]
        if include_bin_on_path:
            clean_path_parts.insert(0, str(self.bin_dir))
        env["PATH"] = os.pathsep.join(clean_path_parts)

        env["MOCK_GDOCS_STATE_PATH"] = str(self.state_path)
        env["MOCK_GDOCS_CALLS_PATH"] = str(self.calls_path)
        env["GDOCS_MEMORY_CACHE_PATH"] = str(self.cache_path)
        env["GDOCS_FALLBACK_BIN"] = str(self.bin_dir / "nonexistent-gdocs")
        env["GDRIVE_FALLBACK_BIN"] = str(self.bin_dir / "nonexistent-gdrive")

        if extra_env:
            for key, value in extra_env.items():
                if value is None:
                    env.pop(key, None)
                else:
                    env[key] = value
        return env

    def run_ctl(
        self,
        *args: str,
        extra_env: dict[str, str | None] | None = None,
        include_bin_on_path: bool = True,
    ) -> subprocess.CompletedProcess[str]:
        self.assertTrue(
            MEMORY_CTL_PATH.is_file(),
            f"Expected CLI script to exist at {MEMORY_CTL_PATH}",
        )
        return subprocess.run(
            [sys.executable, str(MEMORY_CTL_PATH), *args],
            env=self.build_env(extra_env=extra_env, include_bin_on_path=include_bin_on_path),
            text=True,
            capture_output=True,
            check=False,
        )

    def test_resolve_exits_3_when_missing_and_init_is_idempotent(self) -> None:
        missing = self.run_ctl("resolve", "--json")
        self.assertEqual(missing.returncode, 3, f"stderr={missing.stderr}")

        first_init = self.run_ctl("init", "--json")
        self.assertEqual(first_init.returncode, 0, f"stderr={first_init.stderr}")
        first_meta = json.loads(first_init.stdout)
        self.assertIn("doc_id", first_meta)
        self.assertIn("doc_url", first_meta)
        self.assertIn("active_tab_id", first_meta)
        self.assertIn("archive_tab_id", first_meta)
        self.assertNotEqual(first_meta["active_tab_id"], first_meta["archive_tab_id"])
        self.assertTrue(self.cache_path.is_file(), "init must write metadata cache")

        create_calls_after_first = [
            c for c in self.read_calls() if c["tool"] == "gdocs" and c["argv"][:2] == ["mutate", "create"]
        ]
        self.assertEqual(len(create_calls_after_first), 1)

        # Second init with warm cache must reuse without calling mutate create
        second_init = self.run_ctl("init", "--json")
        self.assertEqual(second_init.returncode, 0, f"stderr={second_init.stderr}")
        self.assertEqual(json.loads(second_init.stdout), first_meta)

        # Third init even after deleting local cache must still discover existing Doc in Drive (Single Document Rule)
        self.cache_path.unlink()
        third_init = self.run_ctl("init", "--json")
        self.assertEqual(third_init.returncode, 0, f"stderr={third_init.stderr}")
        self.assertEqual(json.loads(third_init.stdout), first_meta)

        all_create_calls = [
            c for c in self.read_calls() if c["tool"] == "gdocs" and c["argv"][:2] == ["mutate", "create"]
        ]
        self.assertEqual(
            len(all_create_calls),
            1,
            "init must obey Single Document Rule and never create duplicate Memory Docs",
        )

    def test_resolve_filters_non_doc_mime_types_and_resolves_random_tab_ids_by_title(self) -> None:
        target_doc_id = "1MOCK_DOC_ID_" + ("7" * 31)
        self.write_state(
            {
                "auth_ok": True,
                "list_tabs_shape": "nested",
                "search_shape": "wrapped",
                "files": [
                    {
                        "id": "1MOCK_FOLDER_ID_" + ("1" * 28),
                        "name": "Antigravity Memory",
                        "mimeType": "application/vnd.google-apps.folder",
                        "trashed": False,
                    },
                    {
                        "id": "1MOCK_SHEET_ID_" + ("2" * 29),
                        "name": "Antigravity Memory",
                        "mimeType": "application/vnd.google-apps.spreadsheet",
                        "trashed": False,
                    },
                    {
                        "id": target_doc_id,
                        "name": "Antigravity Memory",
                        "mimeType": "application/vnd.google-apps.document",
                        "trashed": False,
                        "tabs": [
                            {
                                "tabId": "t.mockbeta2",
                                "title": "Dream Archive",
                                "index": 0,
                                "content": "# Archive\\n",
                            },
                            {
                                "tabId": "t.mockalpha1",
                                "title": "Active Memory",
                                "index": 1,
                                "content": "# Active\\n",
                            },
                        ],
                    },
                ],
            }
        )

        res = self.run_ctl("resolve", "--json")
        self.assertEqual(res.returncode, 0, f"stderr={res.stderr}")
        meta = json.loads(res.stdout)
        self.assertEqual(meta["doc_id"], target_doc_id)
        self.assertEqual(meta["active_tab_id"], "t.mockalpha1")
        self.assertEqual(meta["archive_tab_id"], "t.mockbeta2")

    def test_init_falls_back_to_drive_search_when_create_json_omits_id(self) -> None:
        self.write_state(
            {
                "auth_ok": True,
                "list_tabs_shape": "flat",
                "create_id_field": "none",
                "files": [],
            }
        )
        res = self.run_ctl("init", "--json")
        self.assertEqual(res.returncode, 0, f"stderr={res.stderr}")
        meta = json.loads(res.stdout)
        self.assertTrue(meta["doc_id"].startswith("1MOCK_DOC_ID_"))

    def test_env_doc_id_overrides_and_invalidates_stale_cache(self) -> None:
        stale_doc_id = "1MOCK_STALE_DOC_" + ("0" * 28)
        override_doc_id = "1MOCK_OVERRIDE_DOC_" + ("9" * 25)

        self.cache_path.write_text(
            json.dumps(
                {
                    "doc_id": stale_doc_id,
                    "doc_url": f"https://docs.google.com/document/d/{stale_doc_id}/edit",
                    "active_tab_id": "t.mockstale1",
                    "archive_tab_id": "t.mockstale2",
                }
            ),
            encoding="utf-8",
        )
        self.write_state(
            {
                "auth_ok": True,
                "list_tabs_shape": "flat",
                "files": [
                    {
                        "id": override_doc_id,
                        "name": "Custom Pinned Memory",
                        "mimeType": "application/vnd.google-apps.document",
                        "trashed": False,
                        "tabs": [
                            {"tabId": "t.mockoverride1", "title": "Active Memory", "index": 0, "content": ""},
                            {"tabId": "t.mockoverride2", "title": "Dream Archive", "index": 1, "content": ""},
                        ],
                    }
                ],
            }
        )

        res = self.run_ctl(
            "resolve",
            "--json",
            extra_env={"ANTIGRAVITY_MEMORY_DOC_ID": override_doc_id},
        )
        self.assertEqual(res.returncode, 0, f"stderr={res.stderr}")
        meta = json.loads(res.stdout)
        self.assertEqual(meta["doc_id"], override_doc_id)
        self.assertEqual(meta["active_tab_id"], "t.mockoverride1")
        self.assertEqual(meta["archive_tab_id"], "t.mockoverride2")

        cached = json.loads(self.cache_path.read_text(encoding="utf-8"))
        self.assertEqual(cached["doc_id"], override_doc_id)
        self.assertEqual(cached["active_tab_id"], "t.mockoverride1")

    def test_append_passes_double_dash_before_positional_leading_hyphen_entry(self) -> None:
        init_res = self.run_ctl("init", "--json")
        self.assertEqual(init_res.returncode, 0, f"stderr={init_res.stderr}")
        meta = json.loads(init_res.stdout)

        # Sanity-verify our strict Cobra shim fails if '--' is omitted before '- [2026-12-23] ...'
        raw_bad = subprocess.run(
            [
                str(self.bin_dir / "gdocs"),
                "mutate",
                "append",
                "--tab",
                meta["active_tab_id"],
                meta["doc_id"],
                "- [2026-12-23] (Preference) Fails without double dash",
            ],
            env=self.build_env(),
            text=True,
            capture_output=True,
            check=False,
        )
        self.assertNotEqual(raw_bad.returncode, 0, "Strict Cobra shim must reject leading '-' arg without '--'")

        self.clear_calls()
        append_res = self.run_ctl(
            "append",
            "--category",
            "Preference",
            "--date",
            "2026-12-23",
            "Prefers dark mode and concise diffs",
        )
        self.assertEqual(append_res.returncode, 0, f"stderr={append_res.stderr}")

        append_calls = [
            c for c in self.read_calls() if c["tool"] == "gdocs" and c["argv"][:2] == ["mutate", "append"]
        ]
        self.assertEqual(len(append_calls), 1)
        argv = append_calls[0]["argv"]
        self.assertIn("--", argv)
        dd_idx = argv.index("--")
        self.assertEqual(
            argv[dd_idx + 1 :],
            [
                meta["doc_id"],
                "- [2026-12-23] (Preference) Prefers dark mode and concise diffs",
            ],
        )

    def test_append_rejects_secrets_mid_sentence_with_exit_2_and_zero_gdocs_calls(self) -> None:
        init_res = self.run_ctl("init", "--json")
        self.assertEqual(init_res.returncode, 0, f"stderr={init_res.stderr}")

        synthetic_secrets = [
            "sk-" + "live-" + "998877665544secret",
            "gh" + "p_" + ("A" * 36),
            "AI" + "za" + ("B" * 35),
            "Bearer " + "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9",
            "-----" + "BEGIN" + " PRIVATE KEY-----",
        ]

        for secret in synthetic_secrets:
            with self.subTest(secret_kind=secret[:6]):
                self.clear_calls()
                res = self.run_ctl(
                    "append",
                    "--category",
                    "Project",
                    "--date",
                    "2026-12-23",
                    f"Staging service uses {secret} when calling upstream.",
                )
                self.assertEqual(res.returncode, 2, f"Expected exit 2 for {secret[:6]}, got {res.returncode}")
                self.assertTrue(res.stderr.strip(), "Expected diagnostic rejection on stderr")
                self.assertEqual(
                    self.read_calls(),
                    [],
                    "Secret guard must exit 2 before invoking gdocs or gdrive",
                )

    def test_check_inbox_detects_empty_template_and_escaped_entries_below_inbox_queue(self) -> None:
        init_res = self.run_ctl("init", "--json")
        self.assertEqual(init_res.returncode, 0, f"stderr={init_res.stderr}")

        fresh_inbox = self.run_ctl("check-inbox", "--json")
        self.assertEqual(fresh_inbox.returncode, 0, f"stderr={fresh_inbox.stderr}")
        fresh_payload = json.loads(fresh_inbox.stdout)
        self.assertEqual(
            fresh_payload,
            {"has_pending": False, "count": 0, "entries": []},
        )

        self.assertEqual(
            self.run_ctl(
                "append",
                "--category",
                "Preference",
                "--date",
                "2026-12-23",
                "Prefers stdlib Python for portable CLI scripts",
            ).returncode,
            0,
        )
        self.assertEqual(
            self.run_ctl(
                "append",
                "--category",
                "Decision",
                "--date",
                "2026-12-23",
                "Store active and archive tiers in two Google Docs tabs",
            ).returncode,
            0,
        )

        # Verify raw active tab content actually has escaped '\- \[2026-12-23\]' lines
        read_res = self.run_ctl("read", "--tab", "active")
        self.assertEqual(read_res.returncode, 0, f"stderr={read_res.stderr}")
        self.assertIn(r"\- \[2026-12-23\]", read_res.stdout)

        populated_inbox = self.run_ctl("check-inbox", "--json")
        self.assertEqual(populated_inbox.returncode, 0, f"stderr={populated_inbox.stderr}")
        populated_payload = json.loads(populated_inbox.stdout)
        self.assertTrue(populated_payload["has_pending"])
        self.assertEqual(populated_payload["count"], 2)
        self.assertEqual(
            populated_payload["entries"],
            [
                "- [2026-12-23] (Preference) Prefers stdlib Python for portable CLI scripts",
                "- [2026-12-23] (Decision) Store active and archive tiers in two Google Docs tabs",
            ],
        )

    def test_read_auto_init_archive_tab_and_fallback_binary_discovery(self) -> None:
        # Without PATH having gdocs/gdrive, fallback binary paths should be used
        read_res = self.run_ctl(
            "read",
            "--tab",
            "archive",
            "--init-if-missing",
            include_bin_on_path=False,
            extra_env={
                "GDOCS_FALLBACK_BIN": str(self.bin_dir / "gdocs"),
                "GDRIVE_FALLBACK_BIN": str(self.bin_dir / "gdrive"),
            },
        )
        self.assertEqual(read_res.returncode, 0, f"stderr={read_res.stderr}")
        self.assertIn("Antigravity Memory — Archive", read_res.stdout)
        self.assertNotIn("{{DATE}}", read_res.stdout)

        read_calls = [
            c for c in self.read_calls() if c["tool"] == "gdocs" and c["argv"][:2] == ["readonly", "read"]
        ]
        self.assertEqual(len(read_calls), 1)
        self.assertIn("--comments=false", read_calls[0]["argv"])

    def test_create_handles_id_and_doc_id_json_fields(self) -> None:
        for field_name in ("id", "doc_id"):
            with self.subTest(field_name=field_name):
                if self.cache_path.exists():
                    self.cache_path.unlink()
                self.write_state(
                    {
                        "auth_ok": True,
                        "list_tabs_shape": "flat",
                        "create_id_field": field_name,
                        "files": [],
                    }
                )
                res = self.run_ctl("init", "--json")
                self.assertEqual(res.returncode, 0, f"stderr={res.stderr}")
                meta = json.loads(res.stdout)
                self.assertTrue(meta["doc_id"].startswith("1MOCK_DOC_ID_"))

    def test_direct_executable_shebang_and_auth_failure_reporting(self) -> None:
        self.assertTrue(
            os.access(MEMORY_CTL_PATH, os.X_OK),
            "memory_ctl.py must have executable permissions (chmod +x)",
        )
        state = self.read_state()
        state["auth_ok"] = False
        self.write_state(state)

        proc = subprocess.run(
            [str(MEMORY_CTL_PATH), "read", "--init-if-missing"],
            env=self.build_env(),
            text=True,
            capture_output=True,
            check=False,
        )
        self.assertEqual(proc.returncode, 1)
        self.assertIn("auth status", proc.stderr)

    def test_bearer_prose_preference_allowed_without_false_positive(self) -> None:
        self.assertEqual(self.run_ctl("init", "--json").returncode, 0)
        res = self.run_ctl(
            "append",
            "--category",
            "Preference",
            "--date",
            "2026-12-23",
            "Prefers Bearer tokens over session cookies for REST services",
        )
        self.assertEqual(res.returncode, 0, f"stderr={res.stderr}")

    def test_stale_cache_pointing_to_deleted_doc_recovers_with_re_resolution(self) -> None:
        first_init = self.run_ctl("init", "--json")
        self.assertEqual(first_init.returncode, 0)
        first_doc_id = json.loads(first_init.stdout)["doc_id"]

        # Simulate external deletion of the cached doc in Drive while local cache remains stale
        state = self.read_state()
        state["files"] = []
        self.write_state(state)

        # resolve must detect cached doc no longer exists and return exit 3 (clearing stale cache)
        resolve_res = self.run_ctl("resolve", "--json")
        self.assertEqual(resolve_res.returncode, 3, f"stdout={resolve_res.stdout} stderr={resolve_res.stderr}")

        # Re-populate cache with deleted ID again and ensure read --init-if-missing recovers cleanly
        self.cache_path.write_text(
            json.dumps(
                {
                    "doc_id": first_doc_id,
                    "doc_url": f"https://docs.google.com/document/d/{first_doc_id}/edit",
                    "active_tab_id": "t.0",
                    "archive_tab_id": "t.mocktab0001",
                }
            ),
            encoding="utf-8",
        )
        recovered_read = self.run_ctl("read", "--tab", "active", "--init-if-missing")
        self.assertEqual(recovered_read.returncode, 0, f"stderr={recovered_read.stderr}")
        self.assertIn("Antigravity Memory", recovered_read.stdout)
        new_cached = json.loads(self.cache_path.read_text(encoding="utf-8"))
        self.assertNotEqual(new_cached["doc_id"], first_doc_id)

    def test_init_preserves_non_empty_existing_single_tab_doc_and_templates_empty_one(self) -> None:
        populated_doc_id = "1MOCK_EXISTING_POPULATED_" + ("5" * 20)
        legacy_content = "# Legacy Memory Notes\n\n* Prefers dark mode in all editors\n* Project codename Helios\n"
        self.write_state(
            {
                "auth_ok": True,
                "list_tabs_shape": "flat",
                "files": [
                    {
                        "id": populated_doc_id,
                        "name": "Antigravity Memory",
                        "mimeType": "application/vnd.google-apps.document",
                        "trashed": False,
                        "tabs": [
                            {
                                "tabId": "t.0",
                                "title": "Tab 1",
                                "index": 0,
                                "content": legacy_content,
                            }
                        ],
                    }
                ],
            }
        )

        init_res = self.run_ctl("init", "--json")
        self.assertEqual(init_res.returncode, 0, f"stderr={init_res.stderr}")
        meta = json.loads(init_res.stdout)
        self.assertEqual(meta["doc_id"], populated_doc_id)
        self.assertEqual(meta["active_tab_id"], "t.0")
        self.assertNotEqual(meta["archive_tab_id"], "t.0")

        # Verify zero batch --replace-all calls targeted the pre-existing populated Active Memory tab
        active_replace_calls = [
            c
            for c in self.read_calls()
            if c["tool"] == "gdocs"
            and c["argv"][:2] == ["mutate", "batch"]
            and "--replace-all" in c["argv"]
            and "t.0" in c["argv"]
        ]
        self.assertEqual(
            active_replace_calls,
            [],
            "init must NOT run --replace-all on a pre-existing populated single-tab Doc",
        )

        # Existing user content in Active Memory must remain completely intact
        active_read = self.run_ctl("read", "--tab", "active")
        self.assertEqual(active_read.returncode, 0, f"stderr={active_read.stderr}")
        self.assertIn("Legacy Memory Notes", active_read.stdout)
        self.assertIn("Project codename Helios", active_read.stdout)

        # Newly created Dream Archive tab must be templated normally
        archive_read = self.run_ctl("read", "--tab", "archive")
        self.assertEqual(archive_read.returncode, 0, f"stderr={archive_read.stderr}")
        self.assertIn("Antigravity Memory — Archive", archive_read.stdout)

        # Conversely, a pre-existing 1-tab Doc whose Tab 1 is empty MUST still get templated
        if self.cache_path.exists():
            self.cache_path.unlink()
        empty_doc_id = "1MOCK_EXISTING_EMPTY_" + ("6" * 24)
        self.write_state(
            {
                "auth_ok": True,
                "list_tabs_shape": "flat",
                "files": [
                    {
                        "id": empty_doc_id,
                        "name": "Antigravity Memory",
                        "mimeType": "application/vnd.google-apps.document",
                        "trashed": False,
                        "tabs": [
                            {
                                "tabId": "t.0",
                                "title": "Tab 1",
                                "index": 0,
                                "content": "   \n",
                            }
                        ],
                    }
                ],
            }
        )

        empty_init = self.run_ctl("init", "--json")
        self.assertEqual(empty_init.returncode, 0, f"stderr={empty_init.stderr}")
        empty_active_read = self.run_ctl("read", "--tab", "active")
        self.assertEqual(empty_active_read.returncode, 0)
        self.assertIn("Recent Captures (Inbox)", empty_active_read.stdout)


if __name__ == "__main__":
    unittest.main()
