from __future__ import annotations

import ast
import hashlib
import pathlib
import re
import subprocess
import tomllib

REPO_ROOT = pathlib.Path(__file__).resolve().parents[2]
RELEASE_VERSION_PATH = REPO_ROOT / "VERSION.txt"
PACKAGE_SRC_DIR = REPO_ROOT / "packages" / "lens-gateway" / "src" / "lens_gateway"
BACKEND_SRC_DIR = REPO_ROOT / "backend" / "src" / "lens_backend"
BACKEND_TESTS_DIR = REPO_ROOT / "backend" / "tests"
ALEMBIC_VERSIONS_DIR = BACKEND_SRC_DIR / "alembic" / "versions"
UV_LOCK_PATH = REPO_ROOT / "uv.lock"
FORBIDDEN_PACKAGE_IMPORTS = (
    "aiosqlite",
    "alembic",
    "fastapi",
    "ijson",
    "jwt",
    "lens_backend",
    "psycopg",
    "pydantic_settings",
    "sqlalchemy",
    "starlette",
)
FORBIDDEN_GATEWAY_DEPENDENCIES = frozenset(
    {
        "aiosqlite",
        "alembic",
        "fastapi",
        "ijson",
        "psycopg",
        "psycopg-binary",
        "pydantic-settings",
        "pyjwt",
        "sqlalchemy",
        "starlette",
        "uvicorn",
    }
)

OFFICIAL_PYPI_URL_RE = re.compile(r"^https://(?:pypi\.org|files\.pythonhosted\.org)/")
NOQA_RE = re.compile(r"#\s*noqa(?:\s|:|$)")
SCOPED_NOQA_RE = re.compile(r"#\s*noqa:\s*[A-Z]+\d*(?:\s*,\s*[A-Z]+\d*)*\s+\S+")
PROCESS_MARKER_RE = re.compile(r"#\s*(?:P\d+\b|\[FIX\]|===|★)")
API_TEST_FILE_RE = re.compile(r"^test_[a-z0-9_]+_api\.py$")
TEST_IMPORT_RE = re.compile(r"^\s*(?:from|import)\s+(?:tests\.)?test_[a-z0-9_]+")

PINNED_ALEMBIC_VERSIONS: dict[str, str] = {
    "a1b2c3d4e5f6_remove_site_sync_rules.py": "2c318ba4d686068327864f827b4c5816b83e77da168bb8bbf94e85182e3c0154",
    "a1b9c3d5e7f0_site_updated_at.py": "c8df6485340162b544081e43f3149226e3d31911de585287b62ddbc416167e25",
    "a2c4e6f8b0d1_site_endpoint_model.py": "7e79049cfd60148563ca875617d706f110e162c4e22f4572a7ce71e7595db868",
    "a2e4b7c98f10_request_log_summary.py": "b73e46590ba0cba61becd30755b0d8f2ae230c6d41b12d84f59ad6e114583dc3",
    "a3c5e7f9b1d2_drop_model_name_prefixes.py": "a5fef6b96ff2f08fd3345a69f6c507062b15fcaebbd139f662e6188310c0bd47",
    "a4c8e2f6b1d9_request_log_billing_units.py": "7032dc8628c00ba0949bbb717b0a71db849e464ae9d5cd874129567d480fb271",
    "a6b7c9d1e3f0_inline_model_group_regex.py": "05c91e4a1067cabdb47b535370a4a3d5ce6cfccc594c91aa583d7d4c75f4a18c",
    "a7b8c9d0e1f2_model_group_headers.py": "2a09e449668dfee2fc3a4b48c7f1d54bdb2817e7003a0f30dcdaf4c7a99a4e74",
    "a8e2c6f0b4d9_drop_credential_model_pattern.py": "53b9e05c157cfac560130ecea0b263e6d68683b0463f83e163b48fe64f18716d",
    "a9d3f7c1e5b2_site_model_sync.py": "13e7b2ef0e44c8d47d7ce6aec83610e9a32694f40a68d4ca21154685ead8dd75",
    "b2c3d4e5f6a7_upstream_rules.py": "ac3bff5d58c9f2aba8c98f56fc61992433e82a464a98fb9e5f5398cb232e1cf1",
    "b2c4d6e8f0a1_unify_site_model_sync.py": "18236ea61af6a6dd6971fba5425d78542b05ad60f968b749eec139c18a0aa1c9",
    "b3d5f7a9c1e2_model_group_match_rules.py": "7d0198dd3a71c809bbf768582be72e97f78ffe85b89e04029bafe14bc2afbe2f",
    "b7e9f1c3a5d2_request_log_rate_multiplier.py": "4acef4c31022917abfdd5782a398398a1bc338c2bb787ff83c540f187a5d2ce1",
    "b9c4e8f1a2d7_model_price_image.py": "396e9a41bb123d5a2f65d9ebe780b8e683838ecaacf61664a7db40820791a31a",
    "b9f3d7a1c5e0_model_group_auto_create_exclusions.py": "2d3d2c098bf2e7ebca057658747424cfd92d0054d3eb602e85c0efe7652c4102",
    "c0d1e2f3a4b5_initial_schema.py": "6a5b0dbe3d85b9123858fd8f258b57a820f86286e77c147be3c5a0588a61ab2b",
    "c1d2e3f4a5b6_model_group_exact_filter.py": "b981e1e039ec17c11099a07024e4b6f5563b588d58e221170adf9b3c41e2d629",
    "c2f4a6b8d0e1_privacy_summary.py": "d38ec196c34d07a54480346f97c0769b89360d9d34c26747258e3cdfa922e5e8",
    "c3d5e7f9a1b2_restore_site_onboard_rules.py": "dad41b723b96f86fe543d0762b18b654510c8e929f8704bb5d6ecb44de2938cb",
    "c4f7a9e2b1d8_retire_group_new_member_position.py": "3a98b185f0b1bfc83e8206e32172b054779b3037ca8ce03631b2de845a5f1d05",
    "c5e7a1d9b3f4_remove_model_rate_server_defaults.py": "3d16106714c867fc4bf7edfd799f017e6c3c9911a4868e1e51363b43b537328c",
    "c7e4a1b2d3f5_credential_model_pattern.py": "68050f0d8063ff129e455cbd1adf428d26ddb5b8a266c3d31c394d86b641cb1f",
    "c7e9a1b3d5f8_regex_rule_library.py": "4b20e03348bb8c492e55d6cff036bf0369a0dbb8fa9ae21e8671ccbc7f5aa57b",
    "c8d4e6f0a1b2_model_group_multimodal_fallbacks.py": "f9913fe4d34f0c3f5181f18a60a49ad2a7f27097760c2e6d9ac2a59b98f7e166",
    "c9f2a4b6d8e0_remove_auto_protocol.py": "e2cd4727a15db665589b3459816f7bdfba30cdc60dce850ea2b298cbccd79622",
    "d1e2f3a4b5c6_overview_agent.py": "2b4b97f4b712cb84dcb95b51ffeb3efd04ac098e1273fe5a5b78d81a223e7752",
    "d2f4a6b8c0e1_scope_model_group_regex.py": "6e9ebad555d81a8740c257ae09c86122141ae36419bcf5c477b1cdfbf7193337",
    "d3e5f7a9b1c4_request_log_privacy_blocked.py": "84967d8e6400ffa239a5d3257fa6178ccf2f206dca26b3ce163860d5f73fd7ae",
    "d4e5f6a7b8c9_protocol_model_auto_sync.py": "c70f37089ff9191a143da5b7c6b64dabc6323fff127ebda64a9024827fb2face",
    "d5a8b3c1e9f7_imported_stats_cutoff.py": "429bda4eed1a13e58bd33dc9a2f45662da86021d20484db3022f023b2011beee",
    "d6f8a0b2c4e6_group_auto_origin.py": "05437bf308ebe73f8990325b61b87da4c5461616cf3a93541908e7c564c1290b",
    "d7f3a9c1e5b2_model_price_mode.py": "2d70c95e1c310e380c3734c29dc96361bdd6c84fffe926cab429dbc783733b07",
    "d9f1b3c5e7a2_model_group_member_pipeline.py": "b4989c8d0aadb30c914be4b9dfb3dd8f4d43f4e926599e7b8f005e9d4aed7019",
    "e0f1a2b3c4d5_site_base_url_kind.py": "26f9e4eb0659b9b7cc23793ae4a607e6344ca1595e27c6a58e8591cea9d60696",
    "e2a6c4f8b0d3_remove_model_group_protocols.py": "1957a58b9150d5c83c8f89e49d93a1de7974aece9adafe3e4dc531b8bf48afcc",
    "e3a6c9f2b5d8_credential_address_scopes.py": "8cb3beb7cc699bb5f5177b4cba9cca4532bf7ffbc2b20dbdb1d531df41f04f14",
    "e3f5a7b9c1d2_remove_model_test_prompts.py": "41e27cfea340e7af6b66226d89d8378ec25f6c4db466f44856f78edb7701c82c",
    "e4a6c8b0d2f1_model_context_windows.py": "6c0b7ed072a03669c55170398c21c09af395e4446210074679b85cbec3fc521d",
    "e7a9b1c3d5f7_drop_group_match_rules.py": "61e56f785d6672428992aeef09d001c69a3f170767f3ce7a4a5bec86beb4913f",
    "e8b5c2d9a4f7_request_log_protocol_config_id.py": "c41c5c4cd461070f5382b4aef38c7ae35c972e444d8bd234194dfc92d5ae96b0",
    "e8f1a2b3c4d5_model_price_manual_override.py": "ed2af8d29a75dbad63db15596f58174af72bfb6943551ba8d418347f68a7f7eb",
    "f1a2b3c4d5e6_model_group_param_override.py": "66c8310144e126b8ce02fb4789dd9e35f5ad59289091e6882660993eb2f7678e",
    "f3b4c5d6e7a8_drop_model_group_origin.py": "928dc1c4ed77dccc586ee0109d3886af91b1dce9325b53469234d97ad1ec562f",
    "f4c5d6e7a8b9_drop_site_sync_rules.py": "a1f97a85d1346e4c6407d0d1aa7d0ac63cead0fabba957ecedd2e7931a23c5db",
    "f6c2d8e0b4a1_site_credential_rates.py": "f6d269530cec93db7e2f7366ec6db4dd74646a377f1ed3a6e82680ac265d2b82",
    "f7a8b9c0d1e2_site_sync_targets.py": "7a7ca4246c3c24ce1ec60f553fbebc61b5c243c0f5abcb5da3e42d6199891aa3",
    "f8b0c2d4e6a8_group_match_rule_override.py": "193706be5cde48fb3e2a804df700fe0318db4713e4903329169ce03be811faf0",
    "f9a2b3c4d5e6_model_price_image_input.py": "bf8e27052fa91f41a542905756af71981e0d77ccce4dd0fb3a8208d7abf43f07",
    "fab3c4d5e6f7_request_log_image_tokens.py": "e2b4619ec6acf30509700740e8a9175903ea6b9238bf9a4be5ebfc3e7c73f0f7",
    "fbc4d5e6f7a8_model_price_free.py": "75eee2802f9827cf28a7cae928660edc5ae2ab2f7bf2a0e2296ca1673d9b6f97",
    "fcd5e6f7a8b9_overview_attribution.py": "9e81b74fcb8faa70c813345118f947ddb49217de069153bf6551d5d6ce0ae93e",
    "fce6f7a8b9c0_remove_plugin_settings.py": "6eb60e658aed6bf66dcfa25d15006952f834cdeadb64517f4e6ed529bdd8c02d",
    "fdf7a8b9c0d1_site_model_listing.py": "97fb25d31c5027d4e822253478f172f177775f13a6266f4223764822fe2a9d35",
    "fef7a8b9c0d1_privacy_history.py": "bf92fccde6c3f1c5a23e0dbd04e156c9e3773a5b62c6a98e28dd46ac03f46e5a",
}


def find_disallowed_uv_lock_urls(lock_text: str) -> list[str]:
    urls = re.findall(r'^url = "(.+)"$', lock_text, re.MULTILINE)
    return [url for url in urls if not OFFICIAL_PYPI_URL_RE.match(url)]


def find_app_hygiene_violations(rel_path: str, source: str) -> list[str]:
    violations: list[str] = []
    for line_no, line in enumerate(source.splitlines(), start=1):
        if "# type: ignore" in line:
            violations.append(f"{rel_path}:{line_no} forbids '# type: ignore'")
        if NOQA_RE.search(line) and not SCOPED_NOQA_RE.search(line):
            violations.append(
                f"{rel_path}:{line_no} requires scoped '# noqa: <code> <reason>'; bare or reasonless noqa is forbidden"
            )
        if PROCESS_MARKER_RE.search(line):
            violations.append(f"{rel_path}:{line_no} forbids process marker comment")
    if "sys.path" in source:
        violations.append(f"{rel_path} must not mutate sys.path")
    tree = ast.parse(source, filename=rel_path)
    if rel_path != "backend/src/lens_backend/cli.py":
        for node in ast.walk(tree):
            if (
                isinstance(node, ast.Compare)
                and isinstance(node.left, ast.Name)
                and node.left.id == "__name__"
            ):
                violations.append(
                    f"{rel_path}:{node.lineno} forbids '__name__ == \"__main__\"' outside backend/src/lens_backend/cli.py"
                )
    return violations


def find_test_convention_violations(rel_path: str, source: str) -> list[str]:
    violations: list[str] = []
    path_obj = pathlib.PurePosixPath(rel_path)
    if (
        len(path_obj.parts) >= 4
        and path_obj.parts[:3] == ("backend", "tests", "api")
        and path_obj.name != "__init__.py"
        and not API_TEST_FILE_RE.match(path_obj.name)
    ):
        violations.append(
            f"{rel_path} must be named test_<area>_api.py under backend/tests/api/"
        )
    for line_no, line in enumerate(source.splitlines(), start=1):
        if TEST_IMPORT_RE.match(line):
            violations.append(
                f"{rel_path}:{line_no} must import shared helpers from conftest instead of another test file"
            )
    return violations


def test_uv_lock_uses_official_pypi_urls() -> None:
    lock_text = UV_LOCK_PATH.read_text(encoding="utf-8")
    assert find_disallowed_uv_lock_urls(lock_text) == []
    assert find_disallowed_uv_lock_urls(
        'url = "https://mirror.example/simple/pkg.whl"'
    ) == ["https://mirror.example/simple/pkg.whl"]


def test_existing_alembic_migrations_are_immutable() -> None:
    for filename, expected_sha256 in PINNED_ALEMBIC_VERSIONS.items():
        path = ALEMBIC_VERSIONS_DIR / filename
        assert path.is_file(), (
            f"Keep existing Alembic migration files unchanged; missing {filename}. "
            "Add a new revision for schema changes."
        )
        actual_sha256 = hashlib.sha256(
            path.read_bytes().replace(b"\r\n", b"\n")
        ).hexdigest()
        assert actual_sha256 == expected_sha256, (
            f"Keep existing Alembic migration files unchanged ({filename} modified). "
            "Add a new revision for schema changes."
        )


def test_backend_app_hygiene_guards() -> None:
    violations: list[str] = []
    for source_dir in (PACKAGE_SRC_DIR, BACKEND_SRC_DIR):
        for path in sorted(source_dir.rglob("*.py")):
            if "alembic" in path.parts:
                continue
            rel_path = path.relative_to(REPO_ROOT).as_posix()
            violations.extend(
                find_app_hygiene_violations(rel_path, path.read_text(encoding="utf-8"))
            )
    assert violations == []

    synthetic_bad = "\n".join(
        [
            "import sys",
            "sys.path.append('/tmp')",
            "x = 1  # type: ignore",
            "y = 2  # noqa",
            "# P1 workaround",
            'if __name__ == "__main__":',
            "    pass",
            "z = 3  # noqa: F401",
            "a = 4  # noqa: F401 required for re-export",
        ]
    )
    caught = find_app_hygiene_violations(
        "backend/src/lens_backend/example.py", synthetic_bad
    )
    assert len(caught) == 6
    assert any(
        "backend/src/lens_backend/example.py:8 requires" in violation
        for violation in caught
    )


def find_forbidden_package_imports(source_dir: pathlib.Path) -> list[str]:
    violations: list[str] = []
    for path in sorted(source_dir.rglob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for node in ast.walk(tree):
            imported: list[str] = []
            if isinstance(node, ast.Import):
                imported = [alias.name for alias in node.names]
            elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
                imported = [node.module]
            for module in imported:
                if module.split(".", 1)[0] in FORBIDDEN_PACKAGE_IMPORTS:
                    violations.append(
                        f"{path.relative_to(REPO_ROOT).as_posix()}:{node.lineno} "
                        f"must not import {module}"
                    )
    return violations


def test_lens_gateway_avoids_backend_and_web_frameworks() -> None:
    assert find_forbidden_package_imports(PACKAGE_SRC_DIR) == []


def test_lens_gateway_has_no_database_or_web_dependencies() -> None:
    pyproject = tomllib.loads(
        (REPO_ROOT / "packages/lens-gateway/pyproject.toml").read_text(encoding="utf-8")
    )
    dependency_names = {
        re.split(r"[<>=!~;\[\s]", dependency, maxsplit=1)[0].lower().replace("_", "-")
        for dependency in pyproject["project"]["dependencies"]
    }
    assert dependency_names.isdisjoint(FORBIDDEN_GATEWAY_DEPENDENCIES)
    assert not (PACKAGE_SRC_DIR / "alembic").exists()
    assert not (PACKAGE_SRC_DIR / "persistence").exists()


def test_package_versions_are_txt_files() -> None:
    for path in (
        RELEASE_VERSION_PATH,
        PACKAGE_SRC_DIR / "VERSION.txt",
        BACKEND_SRC_DIR / "VERSION.txt",
    ):
        version = path.read_text(encoding="utf-8").strip()
        assert re.fullmatch(r"(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)", version)


def test_release_and_application_versions_are_synchronized() -> None:
    release_version = RELEASE_VERSION_PATH.read_text(encoding="utf-8").strip()
    application_version = (
        (BACKEND_SRC_DIR / "VERSION.txt").read_text(encoding="utf-8").strip()
    )
    documentation_version = (
        (REPO_ROOT / "docs/public/version.txt").read_text(encoding="utf-8").strip()
    )
    assert release_version == application_version == documentation_version


def test_backend_test_conventions() -> None:
    violations: list[str] = []
    for path in sorted(BACKEND_TESTS_DIR.rglob("*.py")):
        rel_path = path.relative_to(REPO_ROOT).as_posix()
        violations.extend(
            find_test_convention_violations(rel_path, path.read_text(encoding="utf-8"))
        )
    assert violations == []

    assert find_test_convention_violations("backend/tests/api/bad_name.py", "") != []
    assert (
        find_test_convention_violations(
            "backend/tests/api/test_good_api.py", "from test_other_api import helper\n"
        )
        != []
    )


def test_dotenv_is_not_tracked_by_git() -> None:
    result = subprocess.run(
        ["git", "ls-files", ".env"],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == ""
