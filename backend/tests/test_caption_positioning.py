
import unittest

from app.services.caption_positioning import (
    CaptionPositionError,
    calculate_caption_position,
)


class CaptionPositioningTests(unittest.TestCase):

    def test_one_line_caption_position(self):
        result = calculate_caption_position(401.3, 73.0)

        self.assertAlmostEqual(result.anchor_x, 540.0)
        self.assertAlmostEqual(result.anchor_y, 1350.0)
        self.assertAlmostEqual(result.top, 1277.0)
        self.assertAlmostEqual(result.bottom, 1350.0)
        self.assertTrue(result.fits_vertical)
        self.assertTrue(result.fits_horizontal)

    def test_two_line_caption_position(self):
        result = calculate_caption_position(599.7, 154.0)

        self.assertAlmostEqual(result.top, 1196.0)
        self.assertAlmostEqual(result.bottom, 1350.0)
        self.assertTrue(result.fits_vertical)

    def test_caption_is_centered_horizontally(self):
        result = calculate_caption_position(600.0, 150.0)

        self.assertAlmostEqual(result.center_x, 540.0)

    def test_caption_respects_bottom_margin(self):
        result = calculate_caption_position(600.0, 150.0)

        self.assertAlmostEqual(
            1920.0 - result.bottom,
            570.0,
        )

    def test_caption_outside_frame_is_rejected(self):
        with self.assertRaises(CaptionPositionError):
            calculate_caption_position(600.0, 1500.0)

    def test_caption_wider_than_frame_is_rejected(self):
        with self.assertRaises(CaptionPositionError):
            calculate_caption_position(1200.0, 150.0)

    def test_invalid_alignment_is_rejected(self):
        with self.assertRaises(CaptionPositionError):
            calculate_caption_position(
                600.0,
                150.0,
                profile={"alignment": 5},
            )


if __name__ == "__main__":
    unittest.main()
