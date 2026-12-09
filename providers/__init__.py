"""Provider registry for brokerage positions statement preprocessors."""

from __future__ import annotations

from types import ModuleType

from providers import fidelity, ibkr, schwab

_PROVIDERS: dict[str, ModuleType] = {
    schwab.PROVIDER_NAME.lower(): schwab,
    fidelity.PROVIDER_NAME.lower(): fidelity,
    ibkr.PROVIDER_NAME.lower(): ibkr,
}


def get_provider(name: str) -> ModuleType:
    """Resolve and return the provider module matching ``name``.

    Raises ``ValueError`` with a clear message listing supported providers if ``name``
    is empty or unsupported.
    """
    normalized = (name or "").strip().lower()
    provider = _PROVIDERS.get(normalized)
    if provider is None:
        supported = ", ".join(mod.PROVIDER_NAME for mod in _PROVIDERS.values())
        raise ValueError(
            f"Unsupported provider {name!r}. Supported providers: {supported}."
        )
    return provider


__all__ = ["get_provider", "schwab", "fidelity", "ibkr"]
