"""Synthetic development fixtures shared by the public evaluation contract tests."""

import pytest
import pytest_asyncio

from development.public_api.consumers.evaluation import PROMISE, RECEIPTS, answers, order_case
from domain_kernel import evaluation


@pytest_asyncio.fixture
async def prepared() -> evaluation.PreparedCase:
    case = order_case()
    a, b = case.sources
    return await case.prepare(bindings={a.pin: PROMISE, b.pin: RECEIPTS})


@pytest.fixture
def key(prepared: evaluation.PreparedCase) -> evaluation.Expectations:
    return answers(prepared=prepared)
