import unittest
from pathlib import Path

from test_object_intrinsic_native import _logical_empty_table_cases, add_source


class IntrinsicOracleTests(unittest.TestCase):
    def test_zero_row_authorities_do_not_iterate_or_collapse(self):
        add_source(Path(__file__).resolve().parents[2])
        _logical_empty_table_cases()


if __name__ == '__main__':
    unittest.main()
