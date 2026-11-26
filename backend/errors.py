from typing import Any


class AppError(Exception):
    def __init__(
        self,
        status_code: int,
        code: str,
        message: str,
        *,
        retryable: bool = False,
        details: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.code = code
        self.message = message
        self.retryable = retryable
        self.details = details

    def body(self) -> dict[str, Any]:
        return {
            "error": {
                "code": self.code,
                "message": self.message,
                "retryable": self.retryable,
                "details": self.details,
            }
        }


def stale_session() -> AppError:
    return AppError(
        409,
        "STALE_SESSION",
        "Состояние сессии изменилось. Получите актуальный snapshot и повторите действие.",
    )


def invalid_state(message: str = "Операция недопустима в текущем состоянии.") -> AppError:
    return AppError(409, "INVALID_STATE", message)
