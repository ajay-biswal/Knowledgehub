"""Guardrails that prevent HTTP test fixtures from reaching non-test hosts."""

import pytest

from tests.integration.conftest import _test_url


def test_database_guard_accepts_loopback_test_database(monkeypatch: pytest.MonkeyPatch) -> None:
    url = "postgresql+asyncpg://tester:secret@127.0.0.1:5437/knowledgehub_test"
    monkeypatch.setenv("KNOWLEDGEHUB_TEST_DATABASE_URL", url)

    assert _test_url() == url


@pytest.mark.parametrize(
    "url",
    [
        "postgresql+asyncpg://tester:secret@db.production.example/knowledgehub_test",
        "postgresql+asyncpg://tester:secret@127.0.0.1:5437/knowledgehub",
        "postgresql://tester:secret@127.0.0.1:5437/knowledgehub_test",
        "postgresql+asyncpg://tester:secret@127.0.0.1:5436/knowledgehub_test",
    ],
)
def test_database_guard_rejects_remote_or_non_test_database(
    monkeypatch: pytest.MonkeyPatch,
    url: str,
) -> None:
    monkeypatch.setenv("KNOWLEDGEHUB_TEST_DATABASE_URL", url)

    with pytest.raises(pytest.fail.Exception):
        _test_url()
