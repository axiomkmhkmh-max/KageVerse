class GameError(Exception):
    """Business-rule failure; `code` maps to i18n key err.<code>."""
    def __init__(self, code, **params):
        super().__init__(code)
        self.code = code
        self.params = params
