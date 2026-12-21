"""
documents.py
Step 1 of RAG: read the uploaded file and split it into small chunks.

Each chunk is around 120 words. Every exam question is made from ONE chunk,
which is how VivaVoice makes sure no question comes from outside the document.
"""

import io
import re

import docx       # python-docx, reads .docx files
import pymupdf    # PyMuPDF, reads .pdf files

# A chunk grows until it has about this many words. Change it to make chunks bigger or smaller.
CHUNK_WORDS = 120
# The last sentence of a chunk is repeated at the start of the next one (if it is not
# longer than this), so an idea that crosses the border is never cut in half.
OVERLAP_WORDS = 30
MIN_CHUNK_WORDS = 25   # smaller pieces cannot make a good question


# ---------- Reading the uploaded file ----------
def extract_text(filename: str, data: bytes) -> str:
    """Return all the text of a PDF, DOCX or TXT file."""
    name = filename.lower()
    if name.endswith(".pdf"):
        pdf = pymupdf.open(stream=data, filetype="pdf")
        return "\n".join(page.get_text() for page in pdf)
    if name.endswith(".docx"):
        document = docx.Document(io.BytesIO(data))
        return "\n".join(p.text for p in document.paragraphs)
    if name.endswith(".txt"):
        return data.decode("utf-8", errors="ignore")
    raise ValueError("Only PDF, DOCX or TXT files are allowed.")


# ---------- Cutting the text into chunks ----------
def split_into_sentences(text: str):
    """Sentences of the text. Text without full stops (tables, lists) is cut
    every CHUNK_WORDS words, so one "sentence" can never become a giant chunk."""
    sentences = []
    for sentence in re.split(r"(?<=[.!?])\s+", text):
        words = sentence.split()
        for start in range(0, len(words), CHUNK_WORDS):
            sentences.append(" ".join(words[start:start + CHUNK_WORDS]))
    return sentences


def split_into_chunks(text: str):
    """Group sentences until a chunk has about CHUNK_WORDS words. Each chunk
    starts with the last sentence of the chunk before it (the overlap)."""
    chunks, current, new_words = [], [], 0
    for sentence in split_into_sentences(re.sub(r"\s+", " ", text).strip()):
        current.append(sentence)
        new_words += len(sentence.split())
        if new_words >= CHUNK_WORDS:
            chunks.append(" ".join(current))
            current = [sentence] if len(sentence.split()) <= OVERLAP_WORDS else []
            new_words = 0

    # The words left over at the end
    if new_words >= MIN_CHUNK_WORDS:
        chunks.append(" ".join(current))
    elif new_words and chunks:
        # Too short for its own chunk: add it to the last one (without the overlap)
        chunks[-1] += " " + " ".join(current[1:] if len(" ".join(current).split()) > new_words else current)
    return chunks
