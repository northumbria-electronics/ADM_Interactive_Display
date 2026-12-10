
"""
Initial tests for the ADM Interactive Display LiDAR module.

These checks confirm that the LiDAR node can be imported and
that its main class is available.
"""

import unittest


class TestLidarImports(unittest.TestCase):

    def test_lidar_node_import(self):
        from hardware.lidar_node import LidarNode

        self.assertTrue(callable(LidarNode))


if __name__ == "__main__":
    unittest.main()
