"""stdio entry point for the first LumaVest App Server phase."""

from .connection import run_jsonl_stdio
from .server import AppServer


def main() -> None:
    # Even the stdio host accepts tasks only after server-side classification.
    from lumavest.agent_api import _native_lasp_intent_stage

    server = AppServer(
        intent_stage=_native_lasp_intent_stage,
        require_intent_stage=True,
    )
    run_jsonl_stdio(server)


if __name__ == "__main__":
    main()
