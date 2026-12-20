from app.models import Code


class ToolError(Exception):
    def __init__(self, code: Code, message: str) -> None:
        self.code = code
        self.message = message
        super().__init__(message)
