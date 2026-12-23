import json
import pathlib
import re
import unittest
import xml.etree.ElementTree as ET

REPO_ROOT = pathlib.Path(__file__).resolve().parent.parent

EXCLUDED_DIRS = {".git", ".superpowers", "__pycache__", ".pytest_cache"}

ALLOWED_PLUGIN_KEYS = {
    "$schema",
    "name",
    "displayName",
    "version",
    "description",
    "logo",
    "suggestedPrompts",
    "author",
    "homepage",
    "repository",
    "license",
    "keywords",
    "category",
    "disabled",
}

VALID_GDOCS_BATCH_OPS = {
    "set-default-style",
    "append",
    "append-inline",
    "heading",
    "replace",
    "bullet-list",
    "numbered-list",
    "insert-table",
    "horizontal-rule",
    "page-break",
    "link",
    "insert-image",
    "rich-text",
    "style-table",
    "style-text",
    "style",
    "delete-range",
    "delete-bullets",
    "delete-paragraph-by-text",
    "insert",
    "raw",
}

SEMVER_RE = re.compile(
    r"^(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)"
    r"(?:-[0-9A-Za-z-]+(?:\.[0-9A-Za-z-]+)*)?"
    r"(?:\+[0-9A-Za-z-]+(?:\.[0-9A-Za-z-]+)*)?$"
)

GDOC_ID_RE = re.compile(r"\b1[A-Za-z0-9_-]{42,44}\b")
GDOC_TAB_ID_RE = re.compile(
    r"(?<![A-Za-z0-9_.-])t\.(?!0(?![A-Za-z0-9_-]))[a-z0-9]{8,20}(?![A-Za-z0-9_(-])",
    re.IGNORECASE,
)
CPF_RE = re.compile(r"\b\d{3}\.\d{3}\.\d{3}-\d{2}\b")
CNPJ_RE = re.compile(r"\b\d{2}\.\d{3}\.\d{3}/\d{4}-\d{2}\b")
EMAIL_RE = re.compile(
    r"(?<![A-Za-z0-9._%+-])([A-Za-z0-9._%+-]+)@([A-Za-z0-9.-]+\.[A-Za-z]{2,})\b"
)
SCOPED_PKG_PREFIX_RE = re.compile(r"@[A-Za-z0-9._-]+/$")
VERSION_SPEC_DOMAIN_RE = re.compile(r"^\d+(?:\.\d+)*\.")

ALLOWED_EMAIL_DOMAINS = {
    "example.com",
    "example.org",
    "example.net",
    "users.noreply.github.com",
}

SECRET_PREFIXES = (
    "".join(("sk-", "live-")),
    "".join(("gh", "p_")),
    "".join(("AI", "za")),
    "".join(("-----", "BEGIN")),
)


def iter_repo_files(root: pathlib.Path = REPO_ROOT):
    """Yield all tracked/workspace files under root excluding git & superpowers dirs."""
    for path in sorted(root.rglob("*")):
        if any(part in EXCLUDED_DIRS for part in path.relative_to(root).parts):
            continue
        if path.is_file():
            yield path


def scan_text_for_hygiene_violations(text: str) -> list[str]:
    """Return a list of violation descriptions found in text."""
    violations: list[str] = []

    for match in GDOC_ID_RE.finditer(text):
        token = match.group(0)
        upper_token = token.upper()
        if "MOCK" in upper_token or "EXAMPLE" in upper_token:
            continue
        violations.append(f"hardcoded Google Doc ID pattern: {token[:8]}...")

    for match in GDOC_TAB_ID_RE.finditer(text):
        token = match.group(0)
        upper_token = token.upper()
        if "MOCK" in upper_token or "EXAMPLE" in upper_token:
            continue
        violations.append(f"hardcoded Google Docs tab ID pattern: {token[:6]}...")

    if CPF_RE.search(text):
        violations.append("Brazilian CPF pattern")

    if CNPJ_RE.search(text):
        violations.append("Brazilian CNPJ pattern")

    for match in EMAIL_RE.finditer(text):
        local_part, domain = match.group(1), match.group(2)
        if local_part.startswith(".") or local_part.endswith("."):
            continue
        if domain.startswith((".", "-")) or ".." in domain:
            continue
        if SCOPED_PKG_PREFIX_RE.search(text[: match.start()]):
            continue
        if VERSION_SPEC_DOMAIN_RE.match(domain):
            continue
        normalized_domain = domain.lower()
        if normalized_domain in ALLOWED_EMAIL_DOMAINS:
            continue
        violations.append(f"non-allowlisted email domain: {normalized_domain}")

    for prefix in SECRET_PREFIXES:
        if prefix in text:
            violations.append(f"secret prefix ({prefix[:4]}...)")

    return violations


class TestPluginManifestAndAssets(unittest.TestCase):
    def test_gitignore_preserves_superpowers_exclusion(self):
        gitignore_path = REPO_ROOT / ".gitignore"
        self.assertTrue(gitignore_path.is_file(), ".gitignore must exist")
        lines = {
            line.strip()
            for line in gitignore_path.read_text(encoding="utf-8").splitlines()
            if line.strip() and not line.strip().startswith("#")
        }
        self.assertIn(".superpowers/", lines)

    def test_license_is_apache_2(self):
        license_path = REPO_ROOT / "LICENSE"
        self.assertTrue(license_path.is_file(), "LICENSE must exist")
        content = license_path.read_text(encoding="utf-8")
        self.assertIn("Apache License", content)
        self.assertIn("Version 2.0, January 2004", content)
        self.assertIn("http://www.apache.org/licenses/", content)

    def test_plugin_manifest_schema_compliance(self):
        manifest_path = REPO_ROOT / "plugin.json"
        self.assertTrue(manifest_path.is_file(), "plugin.json must exist")
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        self.assertIsInstance(manifest, dict)

        unexpected_keys = set(manifest.keys()) - ALLOWED_PLUGIN_KEYS
        self.assertEqual(
            unexpected_keys,
            set(),
            f"Unexpected keys in plugin.json: {unexpected_keys}",
        )

        self.assertEqual(
            manifest.get("$schema"),
            "https://antigravity.google/schemas/v1/plugin.json",
        )
        self.assertEqual(manifest.get("name"), "gdocs-agent-memory")
        self.assertEqual(manifest.get("displayName"), "Google Docs Memory")

        version = manifest.get("version")
        self.assertIsInstance(version, str)
        self.assertRegex(version, SEMVER_RE)
        self.assertEqual(version, "1.0.0")

        description = manifest.get("description")
        self.assertIsInstance(description, str)
        self.assertGreaterEqual(len(description), 120)
        self.assertLessEqual(len(description), 160)

        self.assertEqual(manifest.get("logo"), "assets/logo.svg")

        prompts = manifest.get("suggestedPrompts")
        self.assertIsInstance(prompts, list)
        self.assertGreaterEqual(len(prompts), 1)
        self.assertLessEqual(len(prompts), 3)
        for prompt in prompts:
            self.assertIsInstance(prompt, str)
            self.assertTrue(prompt.strip(), "suggestedPrompts entries must be non-empty")

        self.assertEqual(
            manifest.get("author"),
            {
                "name": "Alexandre Freire",
                "url": "https://github.com/alexandrefreire",
            },
        )
        self.assertEqual(
            manifest.get("repository"),
            "https://github.com/alexandrefreire/gdocs-agent-memory",
        )
        self.assertEqual(manifest.get("license"), "Apache-2.0")
        self.assertEqual(
            manifest.get("keywords"),
            ["memory", "google-docs", "dreaming", "context", "persistence"],
        )

    def test_logo_svg_exists_and_is_128x128_square(self):
        logo_path = REPO_ROOT / "assets" / "logo.svg"
        self.assertTrue(logo_path.is_file(), "assets/logo.svg must exist")
        root = ET.fromstring(logo_path.read_text(encoding="utf-8"))
        tag_local = root.tag.split("}")[-1]
        self.assertEqual(tag_local, "svg")
        self.assertEqual(root.attrib.get("width"), "128")
        self.assertEqual(root.attrib.get("height"), "128")
        self.assertEqual(root.attrib.get("viewBox"), "0 0 128 128")


class TestMemoryTemplates(unittest.TestCase):
    EXPECTED_DEFAULT_STYLE = {
        "op": "set-default-style",
        "font_family": "Roboto",
        "font_size": 11,
        "text_color": "#202124",
        "line_spacing": 115,
    }

    def _load_template(self, filename: str) -> tuple[str, list[dict]]:
        path = REPO_ROOT / "skills" / "user-memory" / "assets" / filename
        self.assertTrue(path.is_file(), f"{filename} must exist")
        raw = path.read_text(encoding="utf-8")
        data = json.loads(raw)
        self.assertIsInstance(data, list)
        self.assertGreater(len(data), 1)
        for op in data:
            self.assertIsInstance(op, dict)
            self.assertIn(op.get("op"), VALID_GDOCS_BATCH_OPS)
        return raw, data

    def test_active_template_structure_and_inbox_ending(self):
        raw, ops = self._load_template("active_template.json")
        self.assertEqual(ops[0], self.EXPECTED_DEFAULT_STYLE)
        self.assertIn("{{DATE}}", raw)

        seeded_sections = [
            "Profile & Preferences",
            "Projects & Context",
            "Decisions & Lessons",
        ]
        headings = [
            (idx, op)
            for idx, op in enumerate(ops)
            if op.get("op") == "heading" and str(op.get("level")) == "2"
        ]
        heading_texts = [op.get("text") for _, op in headings]
        for section in seeded_sections:
            self.assertIn(section, heading_texts)

        for idx, op in headings:
            if op.get("text") in seeded_sections:
                self.assertLess(idx + 1, len(ops))
                next_op = ops[idx + 1]
                self.assertEqual(next_op.get("op"), "bullet-list")
                self.assertEqual(next_op.get("items"), ["(None recorded yet)"])

        # Final heading MUST be Recent Captures (Inbox) at level 2,
        # followed ONLY by the Inbox Queue: rich-text callout (no footer!).
        all_headings = [
            (idx, op) for idx, op in enumerate(ops) if op.get("op") == "heading"
        ]
        last_heading_idx, last_heading = all_headings[-1]
        self.assertEqual(last_heading.get("text"), "Recent Captures (Inbox)")
        self.assertEqual(str(last_heading.get("level")), "2")
        self.assertEqual(
            last_heading_idx,
            len(ops) - 2,
            "Recent Captures (Inbox) must be followed only by the Inbox Queue callout box",
        )

        final_op = ops[-1]
        self.assertEqual(final_op.get("op"), "rich-text")
        self.assertTrue(
            final_op.get("paragraph_bg_color"),
            "Inbox Queue callout must set paragraph_bg_color",
        )
        runs = final_op.get("runs", [])
        self.assertGreaterEqual(len(runs), 1)
        combined_text = "".join(run.get("text", "") for run in runs)
        self.assertTrue(
            combined_text.startswith("Inbox Queue:"),
            f"Final callout must start with 'Inbox Queue:', got: {combined_text!r}",
        )

    def test_archive_template_structure(self):
        raw, ops = self._load_template("archive_template.json")
        self.assertEqual(ops[0], self.EXPECTED_DEFAULT_STYLE)
        self.assertIn("{{DATE}}", raw)
        headings = [op.get("text") for op in ops if op.get("op") == "heading"]
        self.assertGreaterEqual(len(headings), 2)


class TestRepoZeroPIIAndSecrets(unittest.TestCase):
    def test_scanner_detects_synthetic_violations_and_allows_mocks(self):
        fake_doc_id = "1" + ("aB3_xY9-" * 5) + "zQ12"
        fake_tab_id = "t." + "iqg1w3dc9q0"
        fake_tab_id_mixed = "t." + "AbCdEf123456"
        fake_cpf = ".".join(("123", "456", "789")) + "-00"
        fake_cnpj = ".".join(("12", "345", "678")) + "/0001-99"
        fake_gmail = "example.user" + "@" + "gmail" + ".com"
        fake_corp_email = "alice.dev" + "@" + "acme-corp.io"
        fake_br_email = "contato" + "@" + "empresa.com.br"
        fake_ghp = "gh" + "p_" + ("x" * 36)
        fake_sk = "sk-" + "live-" + ("y" * 24)
        fake_aiza = "AI" + "za" + ("z" * 35)
        fake_pem = "-----" + "BEGIN" + " PRIVATE KEY-----"

        self.assertTrue(scan_text_for_hygiene_violations(fake_doc_id))
        self.assertTrue(scan_text_for_hygiene_violations(fake_tab_id))
        self.assertTrue(scan_text_for_hygiene_violations(f"?tab={fake_tab_id_mixed}#heading=h.1"))
        self.assertTrue(scan_text_for_hygiene_violations(fake_cpf))
        self.assertTrue(scan_text_for_hygiene_violations(fake_cnpj))
        self.assertTrue(scan_text_for_hygiene_violations(fake_gmail))
        self.assertTrue(scan_text_for_hygiene_violations(fake_corp_email))
        self.assertTrue(scan_text_for_hygiene_violations(f"<mailto:{fake_br_email}>"))
        self.assertTrue(scan_text_for_hygiene_violations(fake_ghp))
        self.assertTrue(scan_text_for_hygiene_violations(fake_sk))
        self.assertTrue(scan_text_for_hygiene_violations(fake_aiza))
        self.assertTrue(scan_text_for_hygiene_violations(fake_pem))

        # Synthetic test placeholders, default t.0 tab, safe email domains, and non-emails must be allowed
        self.assertEqual(scan_text_for_hygiene_violations("DOC_ID_MOCK_123"), [])
        self.assertEqual(
            scan_text_for_hygiene_violations("1MOCK_DOC_ID_" + ("0" * 31)), []
        )
        self.assertEqual(scan_text_for_hygiene_violations("t.0"), [])
        self.assertEqual(scan_text_for_hygiene_violations("t.mocktab1234"), [])
        self.assertEqual(scan_text_for_hygiene_violations("t.alpha1mock"), [])
        self.assertEqual(scan_text_for_hygiene_violations("t.exampletab99"), [])
        self.assertEqual(scan_text_for_hygiene_violations("t.splitlines()"), [])
        self.assertEqual(scan_text_for_hygiene_violations("ET.fromstring(raw)"), [])

        for safe_email in (
            "jane" + "@" + "example.com",
            "bob" + "@" + "example.org",
            "carol" + "@" + "example.net",
            "12345+octocat" + "@" + "users.noreply.github.com",
        ):
            self.assertEqual(
                scan_text_for_hygiene_violations(safe_email),
                [],
                f"Expected safe placeholder email to be allowed: {safe_email}",
            )

        for non_email in (
            "@unittest.mock.patch",
            "@scope/pkg@1.2.3",
            "@angular/core@next.major",
            "react@18.3.canary",
        ):
            self.assertEqual(
                scan_text_for_hygiene_violations(non_email),
                [],
                f"Expected non-email string not to false-positive: {non_email}",
            )

    def test_all_repo_files_contain_zero_pii_or_secrets(self):
        scanned = 0
        all_violations: dict[str, list[str]] = {}
        for file_path in iter_repo_files():
            rel = str(file_path.relative_to(REPO_ROOT))
            text = file_path.read_bytes().decode("utf-8", errors="replace")
            violations = scan_text_for_hygiene_violations(text)
            if violations:
                all_violations[rel] = violations
            scanned += 1

        self.assertGreater(scanned, 0)
        self.assertEqual(
            all_violations,
            {},
            f"Hygiene violations detected in repository files: {all_violations}",
        )

        expected_files = {
            "skills/user-memory/SKILL.md",
            "skills/user-memory/references/dreaming.md",
            "rules/AGENTS.md",
            "README.md",
            "tests/eval_scenarios.md",
            ".github/workflows/ci.yml",
        }
        present_files = {
            str(p.relative_to(REPO_ROOT)) for p in iter_repo_files()
        }
        missing = expected_files - present_files
        self.assertEqual(
            missing,
            set(),
            f"Expected documentation/CI files missing from hygiene scan: {sorted(missing)}",
        )


def parse_simple_frontmatter(markdown_text: str) -> tuple[str, dict[str, str], str]:
    """Parse leading YAML frontmatter using stdlib only; return (raw_block, fields, body)."""
    match = re.match(r"^---\n(.*?)\n---\n(.*)$", markdown_text, re.DOTALL)
    if not match:
        raise ValueError("Missing valid YAML frontmatter delimited by '---'")
    raw_yaml, body = match.group(1), match.group(2)
    fields: dict[str, str] = {}
    for raw_line in raw_yaml.splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        if ":" not in line:
            raise ValueError(f"Unsupported YAML frontmatter line: {raw_line!r}")
        key, val = line.split(":", 1)
        key = key.strip()
        val = val.strip()
        if len(val) >= 2 and val[0] == val[-1] and val[0] in ('"', "'"):
            val = val[1:-1]
        fields[key] = val
    return f"---\n{raw_yaml}\n---", fields, body


class TestSkillDocsAndCI(unittest.TestCase):
    def test_skill_md_frontmatter_word_budget_and_references(self):
        skill_path = REPO_ROOT / "skills" / "user-memory" / "SKILL.md"
        self.assertTrue(skill_path.is_file(), "skills/user-memory/SKILL.md must exist")
        content = skill_path.read_text(encoding="utf-8")

        raw_frontmatter, fields, body = parse_simple_frontmatter(content)
        self.assertLessEqual(
            len(raw_frontmatter),
            1024,
            "SKILL.md YAML frontmatter must be <= 1024 characters",
        )
        self.assertEqual(fields.get("name"), "user-memory")

        description = fields.get("description", "")
        self.assertTrue(
            description.startswith("Use when"),
            f"SKILL.md description must start with 'Use when', got: {description!r}",
        )
        self.assertLessEqual(
            len(description),
            500,
            f"SKILL.md description must be <= 500 chars, got {len(description)}",
        )
        # Description must contain triggering conditions only, never workflow shortcuts
        for forbidden_workflow_token in (
            "memory_ctl.py",
            "--init-if-missing",
            "check-inbox",
            "gdocs",
            "gdrive",
        ):
            self.assertNotIn(
                forbidden_workflow_token,
                description,
                f"SKILL.md description must not leak workflow summary token: {forbidden_workflow_token}",
            )

        word_count = len(content.split())
        self.assertGreater(word_count, 50, "SKILL.md should not be trivially empty")
        self.assertLess(
            word_count,
            200,
            f"SKILL.md total word count must be < 200 words, got {word_count}",
        )

        self.assertIn("python3 ", body)
        self.assertIn("scripts/memory_ctl.py", body)
        self.assertIn("read --init-if-missing", body)
        self.assertIn("append --category", body)
        self.assertIn("Saved to memory:", body)
        self.assertIn("references/dreaming.md", body)

        # Ensure bundled script is never invoked directly without python3 interpreter
        invocations = list(
            re.finditer(
                r"([^\s`'\"()]*scripts/memory_ctl\.py)\s+(resolve|init|read|append|check-inbox)\b",
                body,
            )
        )
        self.assertGreaterEqual(
            len(invocations),
            2,
            "SKILL.md must show concrete memory_ctl.py command invocations",
        )
        bare_invocations = []
        for match in invocations:
            line_start = body.rfind("\n", 0, match.start()) + 1
            prefix_on_line = body[line_start : match.start()]
            if not re.search(r"\bpython3\s+$", prefix_on_line):
                bare_invocations.append(match.group(0))
        self.assertEqual(
            bare_invocations,
            [],
            f"SKILL.md must invoke memory_ctl.py via python3, found bare invocations: {bare_invocations}",
        )

    def test_dreaming_reference_uses_dynamic_resolution_and_fast_exit(self):
        dreaming_path = (
            REPO_ROOT / "skills" / "user-memory" / "references" / "dreaming.md"
        )
        self.assertTrue(
            dreaming_path.is_file(),
            "skills/user-memory/references/dreaming.md must exist",
        )
        content = dreaming_path.read_text(encoding="utf-8")
        self.assertIn("memory_ctl.py check-inbox --json", content)
        self.assertIn("has_pending", content)
        self.assertIn("memory_ctl.py resolve --json", content)
        self.assertIn("active_tab_id", content)
        self.assertIn("archive_tab_id", content)
        self.assertIn("Dreaming Consolidation Log", content)
        self.assertIn("gdocs mutate", content)

    def test_plugin_rules_agents_md_exists_and_enforces_lifecycle(self):
        rules_path = REPO_ROOT / "rules" / "AGENTS.md"
        self.assertTrue(rules_path.is_file(), "rules/AGENTS.md must exist")
        raw_bytes = rules_path.read_bytes()
        self.assertLess(
            len(raw_bytes),
            24000,
            "rules/AGENTS.md must stay well within Antigravity 24KB per-rule cap",
        )
        content = raw_bytes.decode("utf-8")
        self.assertIn("user-memory", content)
        self.assertIn("Session Start", content)
        self.assertIn("Continuous Capture", content)
        self.assertIn("Saved to memory:", content)
        self.assertIn("Secret", content)

    def test_readme_covers_install_prereqs_architecture_and_tests(self):
        readme_path = REPO_ROOT / "README.md"
        self.assertTrue(readme_path.is_file(), "README.md must exist")
        content = readme_path.read_text(encoding="utf-8")

        for required_snippet in (
            "npx skills add alexandrefreire/gdocs-agent-memory",
            "agy plugin install",
            "Customizations",
            "gdocs",
            "gdrive",
            "ANTIGRAVITY_MEMORY_DOC_ID",
            "Active Memory",
            "Dream Archive",
            "python3 -m unittest discover -s tests -v",
        ):
            self.assertIn(
                required_snippet,
                content,
                f"README.md must document {required_snippet!r}",
            )

    def test_eval_scenarios_exists_and_covers_core_behaviors(self):
        eval_path = REPO_ROOT / "tests" / "eval_scenarios.md"
        self.assertTrue(
            eval_path.is_file(), "tests/eval_scenarios.md must exist"
        )
        content = eval_path.read_text(encoding="utf-8")
        for required_topic in (
            "read --init-if-missing",
            "append --category",
            "Saved to memory:",
            "check-inbox --json",
            "Secret",
        ):
            self.assertIn(
                required_topic,
                content,
                f"tests/eval_scenarios.md must cover {required_topic!r}",
            )

    def test_github_actions_ci_workflow_runs_python_matrix(self):
        ci_path = REPO_ROOT / ".github" / "workflows" / "ci.yml"
        self.assertTrue(ci_path.is_file(), ".github/workflows/ci.yml must exist")
        content = ci_path.read_text(encoding="utf-8")
        self.assertIn("ubuntu-latest", content)
        for py_ver in ("3.10", "3.11", "3.12"):
            self.assertIn(
                py_ver,
                content,
                f"CI matrix must include Python {py_ver}",
            )
        self.assertIn("python3 -m unittest discover -s tests -v", content)


if __name__ == "__main__":
    unittest.main()

