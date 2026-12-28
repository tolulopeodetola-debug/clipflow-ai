import unittest

from app.services.caption_service import (
    PLATFORM_PROFILES,
    build_caption_text,
    wrap_caption_group,
)


class CaptionServiceTests(unittest.TestCase):

    def setUp(self):
        self.profile = PLATFORM_PROFILES["vertical"]

    def make_group(self, words):
        return [
            {
                "start": index * 0.3,
                "end": (index + 1) * 0.3,
                "text": word,
            }
            for index, word in enumerate(words)
        ]

    def test_profile_color_is_local(self):
        group = self.make_group(["Hello"])
        self.assertIn("FFFF00", build_caption_text(group, 0, dict(self.profile, highlight="FFFF00"))[0])
        self.assertEqual("Hello", build_caption_text(group, 0, dict(self.profile, highlight=None))[0])
        self.assertIn("00FFFF", build_caption_text(group, 0, self.profile)[0])

    def test_short_caption_stays_on_one_line(self):
        group = self.make_group(["I", "am", "fine"])

        layout = wrap_caption_group(group, self.profile)

        self.assertEqual(len(layout.lines), 1)
        self.assertEqual(layout.lines[0], "I am fine")

    def test_long_caption_uses_pixel_aware_layout(self):
        group = self.make_group(
            ["We", "need", "to", "understand"]
        )

        layout = wrap_caption_group(group, self.profile)

        self.assertEqual(len(layout.lines), 2)
        self.assertEqual(
            layout.lines,
            ("We need to", "understand"),
        )

    def test_three_line_caption_is_supported(self):
        group = self.make_group(
            ["walks", "in", "separately,", "oftentimes"]
        )

        layout = wrap_caption_group(group, self.profile)

        self.assertEqual(len(layout.lines), 3)
        self.assertTrue(layout.fits)

    def test_active_word_is_highlighted(self):
        group = self.make_group(
            ["We", "need", "to", "understand"]
        )

        caption, line_count = build_caption_text(
            group=group,
            active_index=1,
            profile=self.profile,
        )

        self.assertIn(
            r"{\c&H00FFFF&}need{\c&HFFFFFF&}",
            caption,
        )
        self.assertEqual(line_count, 2)

    def test_inactive_words_remain_unhighlighted(self):
        group = self.make_group(
            ["I", "am", "fine"]
        )

        caption, _ = build_caption_text(
            group=group,
            active_index=1,
            profile=self.profile,
        )

        self.assertNotIn(
            r"{\c&H00FFFF&}I{\c&HFFFFFF&}",
            caption,
        )

        self.assertIn(
            r"{\c&H00FFFF&}am{\c&HFFFFFF&}",
            caption,
        )

    def test_line_breaks_are_ass_format(self):
        group = self.make_group(
            ["We", "need", "to", "understand"]
        )

        caption, _ = build_caption_text(
            group=group,
            active_index=0,
            profile=self.profile,
        )

        self.assertIn(r"\N", caption)

    def test_all_words_are_preserved(self):
        words = ["This", "is", "extraordinary"]
        group = self.make_group(words)

        caption, _ = build_caption_text(
            group=group,
            active_index=0,
            profile=self.profile,
        )

        for word in words:
            self.assertIn(word, caption)


if __name__ == "__main__":
    unittest.main()