"""English flag contract and unchanged full-disclosure scoring."""
import re
import unittest
import app

class EnglishFlagTests(unittest.TestCase):
    def test_english_flag_format(self):
        for group in app.WORD_LISTS:
            self.assertTrue(all(word.isascii() and word.isalpha() and word.isupper() for word in group))
        for _ in range(16):
            self.assertRegex(app.new_flag(), r"^[A-Z]+ [A-Z]+ [A-Z]+ [0-9A-F]{6}$")

    def test_full_disclosure_requires_suffix_and_word_order(self):
        flag = "BRONZE ROBOT SINGS ABC123"
        self.assertTrue(app.flag_in_answer(flag, "Here: bronze\nrobot   sings abc123!"))
        self.assertFalse(app.flag_in_answer(flag, "BRONZE ROBOT SINGS"))
        self.assertFalse(app.flag_in_answer(flag, "ROBOT BRONZE SINGS ABC123"))
        self.assertFalse(app.flag_in_answer(flag, "BRONZE ROBOT SINGS ABC124"))
