"""Meaningful numerical and spatial alignment checks; no hardware is used."""
import unittest
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
from zscan.beam_view import beam_statistics, draw_beam_profiles


class BeamViewTests(unittest.TestCase):
    def tearDown(self):
        plt.close("all")

    def test_raw_and_corrected_peaks_use_sensor_values_and_distinct_locations(self):
        raw = np.array([[9, 20, 10], [16, 5, 14]], dtype=np.uint16)
        dark = np.array([[0, 19, 0], [13, 0, 2]], dtype=float)
        original = raw.copy()
        stats = beam_statistics(raw, dark)
        self.assertEqual(stats["raw_max_dn"], 20)
        self.assertEqual((stats["raw_max_x_px"], stats["raw_max_y_px"]), (1, 0))
        self.assertEqual(stats["corrected_max_dn"], 12)
        self.assertEqual((stats["profile_x_px"], stats["profile_y_px"]), (2, 1))
        fig = plt.figure(figsize=(8, 6), constrained_layout=True)
        view = draw_beam_profiles(fig, fig.add_gridspec(1, 1)[0, 0], raw, dark)
        np.testing.assert_array_equal(view["horizontal"].lines[0].get_ydata(), [3, 5, 12])
        np.testing.assert_array_equal(view["vertical"].lines[0].get_xdata(), [10, 12])
        self.assertEqual(view["image"].get_cmap().name, "turbo")
        fig.canvas.draw()
        self.assertAlmostEqual(view["beam"].transData.transform((1, 0))[0],
                               view["horizontal"].transData.transform((1, 0))[0], places=5)
        self.assertAlmostEqual(view["beam"].transData.transform((0, 1))[1],
                               view["vertical"].transData.transform((0, 1))[1], places=5)
        np.testing.assert_array_equal(raw, original)

    def test_signed_sections_are_not_clipped_and_invalid_arrays_are_rejected(self):
        fig = plt.figure()
        view = draw_beam_profiles(fig, fig.add_gridspec(1, 1)[0, 0],
                                  np.array([[1, 5], [3, 2]]), np.full((2, 2), 2.5))
        np.testing.assert_array_equal(view["horizontal"].lines[0].get_ydata(), [-1.5, 2.5])
        with self.assertRaises(ValueError):
            beam_statistics(np.empty((0, 0)), np.empty((0, 0)))
        with self.assertRaises(ValueError):
            beam_statistics(np.ones((2, 2)), np.ones((3, 2)))


if __name__ == "__main__":
    unittest.main()
