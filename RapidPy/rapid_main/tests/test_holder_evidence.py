"""Offline fixtures for the archive analysis. No station or dataset required."""
from collections import Counter
from datetime import datetime
import unittest

import numpy as np

from holder_evidence import compare, modes, moment, parse_blocks, summarize


FIXTURE = """Sample|Direction|Blocks|MsmtType|Block|MsmtNum|X,Y,Z
Rock A|D|1|Z|1|1|0,0,0|2026-05-02 11:22:33
Rock A|D|1|Z|1|2|5,0,0|2026-05-02 11:22:33
Rock A|D|1|S|1|1|2E+0,0,2|2026-05-02 11:22:33
Rock A|D|1|S|1|2|2,1,2|2026-05-02 11:22:33
Rock A|D|1|S|1|3|2,0,2|2026-05-02 11:22:33
Rock A|D|1|S|1|4|4,-1,2|2026-05-02 11:22:33
Rock A|D|1|H|1|1|0,0,1|2026-05-02 11:22:33
Rock A|D|1|H|1|2|0,0,1|2026-05-02 11:22:33
Rock A|D|1|H|1|3|0,0,1|2026-05-02 11:22:33
Rock A|D|1|H|1|4|0,0,1|2026-05-02 11:22:33
"""


class HolderEvidenceTests(unittest.TestCase):
    def test_repeated_blocks_and_interpolation(self):
        counts = Counter()
        first, second = parse_blocks((FIXTURE * 2).splitlines(), counts)
        self.assertEqual(counts["discarded_rows"], 0)
        self.assertEqual(first.time, datetime(2026, 5, 2, 11, 22, 33))
        self.assertEqual((second.sample, second.direction), ("Rock A", "D"))
        np.testing.assert_allclose(first.adjusted, [[1, 0, 2], [0, 1, 2], [-1, 0, 2], [0, -1, 2]])
        np.testing.assert_array_equal(second.holder, [[0, 0, 1]] * 4)

    def test_recover_from_partial_corrupt_or_mixed_blocks(self):
        for corrupt in (FIXTURE.replace("2E+0", "nan"), FIXTURE.replace("S|1|2", "S|1|3"),
                        FIXTURE.replace("D|1|S", "U|1|S"), FIXTURE.replace("2E+0", "1,2")):
            counts = Counter()
            lines = FIXTURE.splitlines()[:4] + (corrupt + FIXTURE).splitlines()
            self.assertEqual(len(list(parse_blocks(lines, counts))), 1)
            self.assertEqual(counts["discarded_rows"], 13)

    def test_four_modes_in_both_windings(self):
        k = np.arange(4)
        expected = [3 - 2j, 2 + 4j, -3 + 1j, -1 - 1j]
        xy = sum(a * (1j ** (m * k)) for a, m in zip(expected, [0, 1, -1, 2]))
        vectors = np.column_stack([xy.real, xy.imag, [0, 1, 2, 3]])
        np.testing.assert_allclose(modes(vectors), expected)
        np.testing.assert_allclose(moment(vectors, "U"), [2, -4, 1.5])
        np.testing.assert_allclose(moment(vectors, "D"), [2, 4, -1.5])

    def test_drift_proxy_is_strict_and_above_gate_is_linear(self):
        block, = parse_blocks(FIXTURE.splitlines(), Counter())
        block.holder[:, 2] = 5
        at_gate = compare(block)
        self.assertFalse(at_gate["above_drift"])
        np.testing.assert_allclose(at_gate["proxy"], [.5, .5, -2])
        block.holder[:, 2] = 6
        above = compare(block)
        self.assertTrue(above["above_drift"])
        np.testing.assert_allclose(above["proxy"], above["vb6"])

    def test_reused_corrections_and_strict_three_hour_window(self):
        blocks = list(parse_blocks((FIXTURE * 4).splitlines(), Counter()))
        for block, hour, z in zip(blocks, (10, 9, 14, 11), (1, 1, 5, 3)):
            block.time = block.time.replace(hour=hour)
            block.holder[:, 2] = z
        result, _ = summarize(blocks, {}, Counter())
        self.assertEqual(result["counts"]["holders"], 3)
        self.assertEqual(result["counts"]["close_pairs"], 1)
        self.assertEqual(result["first_use"], "2026-05-02 09:22:33")
        self.assertEqual(result["change_under_3h"][2], 2)
        self.assertEqual(result["change_over_previous_size"][2], 2)
