import unittest

from app.scriptparse import estimate_speech_seconds, parse_script, split_dialogue


class ScriptParserTests(unittest.TestCase):
    def test_parses_directives_and_lines(self):
        parsed = parse_script(
            """# title: Test Scene
# style: a low-poly corridor
# character MARA: rate=2; pitch=-1
MARA: Hello there.
ORIN: This line has no character directive.
"""
        )
        self.assertEqual(parsed["title"], "Test Scene")
        self.assertEqual(parsed["style"], "a low-poly corridor")
        names = {c["name"] for c in parsed["characters"]}
        self.assertEqual(names, {"MARA", "ORIN"})
        mara = next(c for c in parsed["characters"] if c["name"] == "MARA")
        self.assertEqual(mara["rate"], 2)
        self.assertEqual(mara["pitch"], -1)
        self.assertEqual(len(parsed["units"]), 2)
        self.assertEqual(parsed["units"][0]["character"], "MARA")

    def test_unknown_speaker_is_created(self):
        parsed = parse_script("GHOST: I am still here.")
        self.assertEqual(parsed["units"][0]["character"], "GHOST")
        self.assertEqual(parsed["characters"][0]["name"], "GHOST")

    def test_long_line_splits(self):
        text = "This is a sentence. " * 20
        chunks = split_dialogue(text, max_words=12)
        self.assertGreater(len(chunks), 1)
        self.assertTrue(all(len(c.split()) <= 12 for c in chunks))
        self.assertGreater(estimate_speech_seconds("one two three"), 0)


if __name__ == "__main__":
    unittest.main()
