from typing import Any

__all__ = ["ApplicationService", "create_app"]


def __getattr__(name: str) -> Any:
    if name == "create_app":
        from backend.api import create_app

        return create_app
    if name == "ApplicationService":
        from backend.application import ApplicationService

        return ApplicationService
    raise AttributeError(name)
