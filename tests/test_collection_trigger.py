"""Guard: tests/** changes trigger the collection workflow on main push.

Added 2026-12-29 to manually trigger collection after the scheduled
run did not start, preserving the 2026-12-28 observation date.
"""

import unittest


class CollectionTriggerGuardTest(unittest.TestCase):
    def test_trigger_guard(self):
        self.assertTrue(True)


if __name__ == "__main__":
    unittest.main()
