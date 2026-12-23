import pytest

from opsagent.gateway import Gateway
from opsagent.seed import seed
from opsagent.store import Store


class Clock:
    def __init__(self) -> None:
        self.now = 1_765_000_000.0

    def __call__(self) -> float:
        return self.now


@pytest.fixture
def clock() -> Clock:
    return Clock()


@pytest.fixture
def store() -> Store:
    store = Store()
    seed(store)
    return store


@pytest.fixture
def gateway(store: Store, clock: Clock) -> Gateway:
    return Gateway(store, clock=clock)
