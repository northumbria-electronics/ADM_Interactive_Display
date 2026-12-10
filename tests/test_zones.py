
"""
Initial tests for the ADM Interactive Display zone modules.

These checks confirm that the zone management components can
be imported and that their main classes are available.
"""

import unittest


class TestZoneImports(unittest.TestCase):

    def test_zone_manager_import(self):
        from zones.zone_manager import ZoneManager

        self.assertTrue(callable(ZoneManager))

    def test_zone_monitor_import(self):
        from zones.zone_monitor import ZoneMonitor

        self.assertTrue(callable(ZoneMonitor))

    def test_buffer_manager_import(self):
        from zones.buffer_manager import BufferManager

        self.assertTrue(callable(BufferManager))


if __name__ == "__main__":
    unittest.main()
