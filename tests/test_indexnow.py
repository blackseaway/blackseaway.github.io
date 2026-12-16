import datetime as dt
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
import indexnow  # noqa: E402

NOW = dt.datetime(2026, 12, 16, 12, 0, tzinfo=dt.timezone.utc)


class PickTest(unittest.TestCase):
    def test_parse(self):
        xml = "<urlset><url><loc>https://a/x</loc><lastmod>1</lastmod></url><url><loc>https://a/y</loc></url></urlset>"
        self.assertEqual(indexnow.parse_sitemap(xml), {"https://a/x": "1", "https://a/y": ""})

    def test_new_and_changed(self):
        pages = {"new": "1", "same": "1", "changed_old": "2", "changed_recent": "2"}
        state = {"same": {"lastmod": "1", "sent": "2026-12-10T00:00:00+00:00"},
                 "changed_old": {"lastmod": "1", "sent": "2026-12-15T00:00:00+00:00"},
                 "changed_recent": {"lastmod": "1", "sent": "2026-12-16T06:00:00+00:00"}}
        self.assertEqual(sorted(indexnow.pick(pages, state, NOW)), ["changed_old", "new"])


if __name__ == "__main__":
    unittest.main()
