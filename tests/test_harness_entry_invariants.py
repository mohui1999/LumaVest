"""CI guards for the production Agent entry points and transport contract."""

import ast
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def _string_literal(node: ast.AST) -> str | None:
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    return None


def _registered_post_routes(source: str) -> set[str]:
    """Collect POST paths from FastAPI router decorators and add_api_route calls."""
    tree = ast.parse(source)
    prefixes: dict[str, str] = {}
    for node in ast.walk(tree):
        if isinstance(node, (ast.Assign, ast.AnnAssign)):
            value = node.value
            if not isinstance(value, ast.Call):
                continue
            function = value.func
            is_router = (
                isinstance(function, ast.Name) and function.id == "APIRouter"
            ) or (isinstance(function, ast.Attribute) and function.attr == "APIRouter")
            if not is_router:
                continue
            targets = node.targets if isinstance(node, ast.Assign) else [node.target]
            prefix = next(
                (
                    _string_literal(keyword.value)
                    for keyword in value.keywords
                    if keyword.arg == "prefix"
                ),
                "",
            )
            for target in targets:
                if isinstance(target, ast.Name):
                    prefixes[target.id] = prefix or ""

    routes: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            for decorator in node.decorator_list:
                if not isinstance(decorator, ast.Call) or not isinstance(
                    decorator.func, ast.Attribute
                ):
                    continue
                if decorator.func.attr not in {"post", "api_route"} or not isinstance(
                    decorator.func.value, ast.Name
                ):
                    continue
                if decorator.func.attr == "api_route":
                    methods = next(
                        (
                            keyword.value
                            for keyword in decorator.keywords
                            if keyword.arg == "methods"
                        ),
                        None,
                    )
                    if not isinstance(methods, (ast.List, ast.Tuple)) or not any(
                        _string_literal(method) == "POST" for method in methods.elts
                    ):
                        continue
                path = _string_literal(decorator.args[0]) if decorator.args else None
                if path is not None:
                    routes.add(prefixes.get(decorator.func.value.id, "") + path)
        if not isinstance(node, ast.Call) or not isinstance(node.func, ast.Attribute):
            continue
        if node.func.attr != "add_api_route" or not isinstance(node.func.value, ast.Name):
            continue
        path = _string_literal(node.args[0]) if node.args else None
        methods = next(
            (keyword.value for keyword in node.keywords if keyword.arg == "methods"),
            None,
        )
        if path is None or not isinstance(methods, (ast.List, ast.Tuple)):
            continue
        if any(_string_literal(method) == "POST" for method in methods.elts):
            routes.add(prefixes.get(node.func.value.id, "") + path)
    return routes


class TestHarnessEntryInvariants:
    def test_route_scanner_handles_supported_fastapi_post_registrations(self):
        source = """
router = APIRouter(prefix='/api/agent')

@router.post('/stream')
def stream():
    pass

@router.api_route('/stream', methods=['POST'])
def stream_via_api_route():
    pass

router.add_api_route('/stream', stream, methods=['POST'])
"""
        assert _registered_post_routes(source) == {"/api/agent/stream"}

    def test_production_routes_do_not_restore_legacy_agent_stream(self):
        routes = set()
        for path in sorted((ROOT / "lumavest").rglob("*.py")):
            routes.update(_registered_post_routes(path.read_text(encoding="utf-8")))
        assert "/api/agent/stream" not in routes

    def test_frontend_does_not_restore_sse_transport_fallback(self):
        forbidden = re.compile(
            r"VITE_AGENT_TRANSPORT|\bEventSource\b|text/event-stream|/api/agent/stream",
            re.IGNORECASE,
        )
        violations = []
        source_root = ROOT / "web" / "src"
        for path in sorted(source_root.rglob("*")):
            if path.suffix.lower() not in {".js", ".jsx", ".ts", ".tsx"}:
                continue
            for line_number, line in enumerate(
                path.read_text(encoding="utf-8").splitlines(), start=1
            ):
                if forbidden.search(line):
                    violations.append(f"{path.relative_to(ROOT)}:{line_number}: {line.strip()}")
        assert not violations, "Legacy SSE transport markers found:\n" + "\n".join(violations)

    def test_runtime_controller_production_construction_supplies_intent_stage(self):
        """The constructor contract is covered separately by test_app_server_intent_stage."""
        production_root = ROOT / "lumavest"
        missing_stage = []
        for path in sorted(production_root.rglob("*.py")):
            tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
            for node in ast.walk(tree):
                if not isinstance(node, ast.Call):
                    continue
                function = node.func
                if not isinstance(function, ast.Name) or function.id != "AppServer":
                    continue
                keywords = {keyword.arg: keyword.value for keyword in node.keywords}
                if "runtime_controller" not in keywords:
                    continue
                stage = keywords.get("intent_stage")
                if stage is None or (
                    isinstance(stage, ast.Constant) and stage.value is None
                ):
                    missing_stage.append(f"{path.relative_to(ROOT)}:{node.lineno}")
        assert not missing_stage, (
            "RuntimeController-enabled production AppServer construction must pass "
            "a server-owned intent_stage: " + ", ".join(missing_stage)
        )

    def test_real_oidc_acceptance_workflow_is_manual_environment_gated_and_secret_safe(self):
        workflow = ROOT / ".github" / "workflows" / "oidc-acceptance.yml"
        source = workflow.read_text(encoding="utf-8")

        assert "workflow_dispatch:" in source
        assert "type: environment" in source
        assert "environment: ${{ inputs.environment }}" in source
        assert "if: github.ref == 'refs/heads/main'" in source
        assert "permissions:\n  contents: read" in source
        assert not re.search(r"(?m)^\s+(push|pull_request):", source)
        assert "secrets.OIDC_ACCEPTANCE_BEARER_TOKEN" in source
        assert "LUMAVEST_OIDC_ACCEPTANCE_BEARER_TOKEN" in source
        assert "Required GitHub Environment secret OIDC_ACCEPTANCE_BEARER_TOKEN is missing." in source
        assert "test_real_oidc_acceptance_verifies_identity_and_authorized_principal" in source
        assert "upload-artifact" not in source
