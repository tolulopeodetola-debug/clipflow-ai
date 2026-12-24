
import unittest

from app.services.caption_layout import (
    CaptionLayoutError,
    DEFAULT_PROFILE,
    layout_caption_group,
)


class CaptionLayoutTests(unittest.TestCase):

    def test_short_caption_stays_on_one_line(self):
        result = layout_caption_group(["I", "am", "fine"])

        self.assertEqual(len(result.lines), 1)
        self.assertEqual(result.lines[0], "I am fine")
        self.assertTrue(result.fits)

    def test_long_caption_uses_two_lines_when_possible(self):
        result = layout_caption_group(
            ["We", "need", "to", "understand"]
        )

        self.assertEqual(len(result.lines), 2)
        self.assertEqual(
            " ".join(result.lines),
            "We need to understand",
        )
        self.assertTrue(result.fits)

    def test_balanced_split_is_selected(self):
        result = layout_caption_group(
            ["We", "need", "to", "understand"]
        )

        self.assertEqual(
            result.lines,
            ("We need to", "understand"),
        )

        width_difference = abs(
            result.line_widths[0] - result.line_widths[1]
        )

        self.assertLess(width_difference, 20)

    def test_every_line_respects_available_width(self):
        result = layout_caption_group(
            ["We", "need", "to", "understand"]
        )

        for width in result.line_widths:
            self.assertLessEqual(
                width,
                result.available_text_width,
            )

        self.assertLessEqual(
            result.block_width + DEFAULT_PROFILE["safety_buffer"],
            result.available_width,
        )

    def test_layout_accounts_for_outline_and_shadow(self):
        result = layout_caption_group(["I", "am", "fine"])

        decoration_allowance = (
            2 * DEFAULT_PROFILE["outline"]
            + 2 * DEFAULT_PROFILE["shadow"]
        )

        self.assertAlmostEqual(
            result.block_width,
            result.text_width + decoration_allowance,
        )

    def test_safety_buffer_reduces_usable_width(self):
        result = layout_caption_group(["I", "am", "fine"])

        expected_width = (
            DEFAULT_PROFILE["play_res_x"]
            - DEFAULT_PROFILE["margin_left"]
            - DEFAULT_PROFILE["margin_right"]
            - 2 * DEFAULT_PROFILE["outline"]
            - 2 * DEFAULT_PROFILE["shadow"]
            - DEFAULT_PROFILE["safety_buffer"]
        )

        self.assertAlmostEqual(
            result.available_text_width,
            expected_width,
        )

        self.assertEqual(result.available_text_width, 796.0)

    def test_previously_invalid_groups_use_three_lines(self):
        difficult_groups = [
            ["walks", "in", "separately,", "oftentimes"],
            ["they", "start", "grabbing", "expensive"],
            ["over", "again", "because", "eventually"],
            ["different", "Lululemon", "stores", "and"],
            ["collecting", "evidence", "against", "them."],
            ["And", "they", "immediately", "contact"],
            ["Anyway,", "eventually", "Jay", "Icon"],
        ]

        for words in difficult_groups:
            with self.subTest(words=words):
                result = layout_caption_group(words)

                self.assertLessEqual(len(result.lines), 3)
                self.assertTrue(result.fits)

                for width in result.line_widths:
                    self.assertLessEqual(
                        width,
                        result.available_text_width,
                    )

    def test_impossible_single_word_raises_error(self):
        narrow_profile = {
            **DEFAULT_PROFILE,
            "play_res_x": 300,
            "margin_left": 100,
            "margin_right": 100,
        }

        with self.assertRaises(CaptionLayoutError):
            layout_caption_group(
                ["extraordinary"],
                profile=narrow_profile,
            )

    def test_empty_caption_raises_error(self):
        with self.assertRaises(CaptionLayoutError):
            layout_caption_group([])

    def test_max_lines_can_be_limited_to_two(self):
        two_line_profile = {
            **DEFAULT_PROFILE,
            "max_lines": 2,
        }

        with self.assertRaises(CaptionLayoutError):
            layout_caption_group(
                ["walks", "in", "separately,", "oftentimes"],
                profile=two_line_profile,
            )


if __name__ == "__main__":
    unittest.main()
