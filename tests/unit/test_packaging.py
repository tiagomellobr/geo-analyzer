"""T-018.1 e T-019.1 — o que a instalacao padrao baixa, e o que nao baixa."""

from __future__ import annotations

import tomllib
from pathlib import Path

PYPROJECT = Path(__file__).resolve().parents[2] / "pyproject.toml"


def _project() -> dict[str, object]:
    with PYPROJECT.open("rb") as handle:
        return dict(tomllib.load(handle)["project"])


def _names(requirements: list[str]) -> set[str]:
    """`"httpx>=0.27"` -> `"httpx"`."""
    return {req.split(">")[0].split("=")[0].split("[")[0].strip() for req in requirements}


def test_prometheus_client_e_dependencia_padrao() -> None:
    """T-018.1: `/metrics` e feature do produto, nao extra."""
    assert "prometheus-client" in _names(_project()["dependencies"])  # type: ignore[arg-type]


def test_tracing_e_um_extra_e_nao_entra_na_instalacao_padrao() -> None:
    """T-019.1 e CA-019.2: `make install` nao baixa OpenTelemetry."""
    projeto = _project()
    padrao = _names(projeto["dependencies"])  # type: ignore[arg-type]
    extras = dict(projeto["optional-dependencies"])  # type: ignore[arg-type]

    assert not any(nome.startswith("opentelemetry") for nome in padrao)
    assert not any(
        nome.startswith("opentelemetry")
        for nome in _names(extras["dev"])  # type: ignore[arg-type]
    )

    tracing = _names(extras["tracing"])  # type: ignore[arg-type]
    assert {
        "opentelemetry-sdk",
        "opentelemetry-exporter-otlp",
        "opentelemetry-instrumentation-fastapi",
        "opentelemetry-instrumentation-httpx",
        "opentelemetry-instrumentation-sqlalchemy",
    } <= tracing
