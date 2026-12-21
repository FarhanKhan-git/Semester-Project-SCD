"""Tests for backend/documents.py: reading uploaded files and splitting them into chunks."""

import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))   # the project folder
import tests  # noqa: E402,F401  (runs tests/__init__.py: lets us import the backend files)

import io
import unittest

import docx

import documents


def make_sentences(count: int, words_each: int = 10) -> str:
    """Build `count` sentences of `words_each` words, e.g. 'Word1 word2 ... word10.'"""
    return " ".join(" ".join(f"w{s}x{i}" for i in range(words_each)) + "." for s in range(count))


class ExtractTextTest(unittest.TestCase):

    def test_reads_txt_file(self):
        self.assertEqual(documents.extract_text("notes.txt", b"Software testing"), "Software testing")

    def test_extension_is_not_case_sensitive(self):
        self.assertEqual(documents.extract_text("NOTES.TXT", b"Hello"), "Hello")

    def test_reads_docx_file(self):
        document = docx.Document()
        document.add_paragraph("Unit testing checks small parts.")
        document.add_paragraph("Integration testing checks parts together.")
        buffer = io.BytesIO()
        document.save(buffer)

        text = documents.extract_text("chapter.docx", buffer.getvalue())
        self.assertIn("Unit testing checks small parts.", text)
        self.assertIn("Integration testing checks parts together.", text)

    def test_unsupported_file_raises_error(self):
        with self.assertRaises(ValueError):
            documents.extract_text("picture.png", b"\x89PNG")

    def test_invalid_utf8_does_not_crash(self):
        self.assertIn("abc", documents.extract_text("bad.txt", b"abc\xff\xfe"))


class SplitIntoChunksTest(unittest.TestCase):

    def test_short_text_gives_no_chunks(self):
        # Fewer than 25 words cannot make a good question
        self.assertEqual(documents.split_into_chunks("Too short. Only a heading."), [])

    def test_empty_text_gives_no_chunks(self):
        self.assertEqual(documents.split_into_chunks(""), [])

    def test_long_text_is_split_into_several_chunks(self):
        chunks = documents.split_into_chunks(make_sentences(40))   # 400 words
        self.assertGreater(len(chunks), 1)

    def test_each_chunk_has_about_chunk_words(self):
        chunks = documents.split_into_chunks(make_sentences(40))
        for chunk in chunks[:-1]:                                 # the last one may be shorter
            self.assertGreaterEqual(len(chunk.split()), documents.CHUNK_WORDS)
        for chunk in chunks:
            self.assertGreaterEqual(len(chunk.split()), 25)

    def test_no_words_are_lost(self):
        for count in range(3, 60):        # every possible length of the last chunk
            text = make_sentences(count)
            chunks = documents.split_into_chunks(text)
            words = list(dict.fromkeys(" ".join(chunks).split()))    # without the overlap
            self.assertEqual(words, text.split())

    def test_next_chunk_starts_with_the_last_sentence_of_the_one_before(self):
        chunks = documents.split_into_chunks(make_sentences(40))
        for before, after in zip(chunks, chunks[1:]):
            last_sentence = before.split(". ")[-1]
            self.assertTrue(after.startswith(last_sentence))

    def test_text_without_full_stops_is_still_split(self):
        text = " ".join(f"word{i}" for i in range(500))
        chunks = documents.split_into_chunks(text)
        self.assertGreaterEqual(len(chunks), 4)
        self.assertEqual(" ".join(chunks), text)

    def test_sentences_are_never_cut_in_half(self):
        for chunk in documents.split_into_chunks(make_sentences(40)):
            self.assertTrue(chunk.endswith("."))

    def test_extra_spaces_and_newlines_are_cleaned(self):
        chunks = documents.split_into_chunks(make_sentences(5).replace(" ", "  \n "))
        self.assertEqual(len(chunks), 1)
        self.assertNotIn("\n", chunks[0])
        self.assertNotIn("  ", chunks[0])


if __name__ == "__main__":
    unittest.main()
