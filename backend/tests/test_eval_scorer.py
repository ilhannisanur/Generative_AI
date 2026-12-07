"""Tests for eval/score.py: the reference solutions pass their hidden suites through it."""

import asyncio
import importlib.util
import uuid
from collections.abc import Iterator
from pathlib import Path
from types import ModuleType

import docker
import pytest

from app.config import get_settings
from app.sandbox.container import Sandbox, volume_name
from app.tools import ToolContext, execute_tool

EVAL_DIR = Path(__file__).resolve().parents[2] / "eval"
SPECS = [
    "csv_stats",
    "expense_splitter",
    "lru_cache",
    "markdown_to_html",
    "rate_limiter",
    "tip_calculator_page",
    "todo_cli",
    "url_shortener",
    "word_freq",
]


def _load_scorer() -> ModuleType:
    spec = importlib.util.spec_from_file_location("eval_score", EVAL_DIR / "score.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


scorer = _load_scorer()


def test_every_spec_has_hidden_tests_and_a_reference() -> None:
    assert scorer.spec_names() == SPECS
    for name in SPECS:
        assert list((EVAL_DIR / "hidden_tests" / name).glob("test_*.py")), name
        assert any((EVAL_DIR / "reference" / name).iterdir()), name


def test_unknown_spec_is_rejected() -> None:
    with pytest.raises(ValueError, match="Unknown spec"):
        scorer.score(None, get_settings(), "chess_engine")


@pytest.fixture
def client() -> Iterator[docker.DockerClient]:
    docker_client = docker.from_env()
    try:
        yield docker_client
    finally:
        docker_client.close()


@pytest.mark.docker
@pytest.mark.parametrize("spec", SPECS)
def test_reference_solution_passes_hidden_tests(client: docker.DockerClient, spec: str) -> None:
    result = scorer.score(client, get_settings(), spec)
    assert result.failed == 0, result.failures
    assert result.passed > 0


@pytest.fixture
def finished_run(client: docker.DockerClient) -> Iterator[str]:
    """A run whose container is gone and whose workspace holds the LRU cache reference."""
    run_id = f"test-{uuid.uuid4().hex[:12]}"
    box = Sandbox.create(client, get_settings(), run_id)
    ctx = ToolContext(sandbox=box, owned_files=None)
    content = (EVAL_DIR / "reference" / "lru_cache" / "lru_cache.py").read_text(encoding="utf-8")
    try:
        output = asyncio.run(
            execute_tool("write_file", {"path": "lru_cache.py", "content": content}, ctx)
        )
        assert not output.is_error, output.text
    finally:
        box.remove()
    try:
        yield run_id
    finally:
        client.volumes.get(volume_name(run_id)).remove(force=True)


def _volume_listing(client: docker.DockerClient, run_id: str) -> str:
    output: bytes = client.containers.run(
        get_settings().sandbox_image,
        ["ls", "-A", "/workspace"],
        volumes={volume_name(run_id): {"bind": "/workspace", "mode": "ro"}},
        network_disabled=True,
        remove=True,
    )
    return output.decode()


@pytest.mark.docker
def test_scoring_a_run_leaves_its_volume_untouched(
    client: docker.DockerClient, finished_run: str
) -> None:
    result = scorer.score(client, get_settings(), "lru_cache", run_id=finished_run)
    assert (result.failed, result.passed) == (0, 13)
    assert _volume_listing(client, finished_run) == "lru_cache.py\n"
    assert not client.volumes.list(filters={"name": "devteam-ws-score-"})


@pytest.mark.docker
def test_a_run_without_the_module_fails(client: docker.DockerClient, finished_run: str) -> None:
    result = scorer.score(client, get_settings(), "url_shortener", run_id=finished_run)
    assert result.passed == 0
    assert result.failed == 1
    assert "No module named 'url_shortener'" in result.failures[0].message


@pytest.mark.docker
def test_unknown_run_raises(client: docker.DockerClient) -> None:
    with pytest.raises(docker.errors.NotFound):
        scorer.score(client, get_settings(), "lru_cache", run_id="does-not-exist")
