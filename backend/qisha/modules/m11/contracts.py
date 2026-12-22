"""Public M11 report/export failure contract."""

class ReportError(Exception):
    def __init__(self, status, code):
        super().__init__(code)
        self.status = status
        self.code = code

