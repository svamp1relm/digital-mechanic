import pytest

from tests.support.harness import Harness, build_harness


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


@pytest.fixture
def harness() -> Harness:
    return build_harness()


@pytest.fixture
def harness_factory():
    return build_harness
