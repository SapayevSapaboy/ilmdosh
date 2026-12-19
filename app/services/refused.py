class Refused(Exception):
    """The panel cannot do it. The code is a key of "refused.*" in locales/admin.json."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code
