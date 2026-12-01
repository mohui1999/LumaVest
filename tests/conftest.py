"""Keep test databases and configuration away from the user's installation."""

from contextlib import ExitStack
from pathlib import Path
from tempfile import TemporaryDirectory

import pytest
from smoke_environment import isolated_lumavest


def pytest_configure(config: pytest.Config) -> None:
    stack = ExitStack()
    config.add_cleanup(stack.close)
    root = stack.enter_context(TemporaryDirectory(prefix="lumavest-pytest-"))
    stack.enter_context(isolated_lumavest(Path(root)))
