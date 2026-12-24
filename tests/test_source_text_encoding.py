"""Backend text must not contain UTF-8 bytes that were read as a Windows code page."""
import unittest
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1] / "backend"
# The exact engines are versioned replay evidence with their own encoding check.
ENGINE_SOURCES = "qisha/modules/m06/engine*.py"


def corrupted_text(text):
    """Return non-ASCII tokens that are UTF-8 bytes decoded as a Windows code page."""
    found = []
    for token in "".join(c if ord(c) > 127 else " " for c in text).split(" "):
        for encoding in ("cp1256", "cp1252"):
            try:
                if token and token.encode(encoding).decode("utf-8") != token:
                    found.append(token)
                    break
            except UnicodeError:
                continue
    return found


class SourceTextEncodingTests(unittest.TestCase):
    def test_detector_recognizes_corruption_and_accepts_real_arabic(self):
        arabic = "\u063a\u064a\u0631 \u0645\u0648\u062c\u0648\u062f"
        for encoding in ("cp1256", "cp1252"):
            damaged = "\u063a\u0628\u0644".encode().decode(encoding)
            self.assertTrue(corrupted_text(f'"{damaged}"'), encoding)
        self.assertTrue(corrupted_text(arabic.encode().decode("cp1256")))
        self.assertEqual(corrupted_text(arabic + " \u2014 \u2019 \u066b \u066a"), [])

    def test_backend_sources_have_no_corrupted_text(self):
        engines = set(BACKEND.glob(ENGINE_SOURCES))
        paths = [path for suffix in ("*.py", "*.json", "*.sql")
                 for path in BACKEND.rglob(suffix) if path not in engines]
        self.assertGreater(len(paths), 50)
        for path in sorted(paths):
            with self.subTest(path=path.relative_to(BACKEND).as_posix()):
                text = path.read_text(encoding="utf-8")
                self.assertNotIn("\ufffd", text)
                self.assertEqual([ascii(token) for token in corrupted_text(text)], [])


if __name__ == "__main__":
    unittest.main()
