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


if __name__ == "__main__":
    unittest.main()
