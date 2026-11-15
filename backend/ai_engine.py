"""
ai_engine.py
Question generation and answer grading.

TWO DESIGN PATTERNS ARE USED IN THIS FILE
-----------------------------------------
1. STRATEGY
   "Strategy" means: several interchangeable ways of doing the same job.
   Here the job is "make a question" and "grade an answer". Each way is a
   class with the same two methods:

       AIEngine            -> the common blueprint (abstract class)
         |- KeywordEngine  -> works offline with simple keyword rules (used now)
         |- GeminiEngine   -> will call Google Gemini (connected later)

   The rest of the project only talks to "an AIEngine". It does not know or
   care which one it is, so we can swap engines without touching main.py.

2. FACTORY
   AIEngineFactory.create("keyword") builds the right engine from a name.
   The name comes from the AI_ENGINE setting, so the engine can be changed
   without editing the code that uses it:

       Windows PowerShell:   $env:AI_ENGINE = "gemini"

   Everywhere else we simply call get_engine().
"""

import os
import re
from abc import ABC, abstractmethod
from collections import Counter

# ===========================================================================
# PART 1: Word helpers used by the keyword engine
# ===========================================================================

# Very common words that are ignored when looking for important words
STOP_WORDS = set("""
a an the and or but if then than so of to in on at by for with from into onto
is are was were be been being am do does did done has have had having this that
these those it its they them their there here which who whom whose what when
where why how all any both each few more most other some such no nor not only own
same too very can will just should could would may might must also as about above
below between through during before after again further once our we you your he
she his her i me my us one two three use used using many much within without
often usually because every whether while like make makes made part parts example
document chapter section figure table page introduction
""".split())


def stem(word: str) -> str:
    """Very simple stemming so that 'testing', 'tests' and 'test' all match."""
    for ending in ("ing", "ed", "es", "s"):
        if word.endswith(ending) and len(word) - len(ending) >= 4:
            return word[: -len(ending)]
    return word


def words_of(text: str):
    """All meaningful lowercase words of a text (stop words removed)."""
    return [w for w in re.findall(r"[a-z][a-z\-]{2,}", text.lower()) if w not in STOP_WORDS]


def keywords(text: str, top: int = 8):
    """The most frequent meaningful word stems in a piece of text."""
    return [w for w, _ in Counter(stem(w) for w in words_of(text)).most_common(top)]


def topics(text: str):
    """Candidate topics for a question: repeated two-word phrases first
    (e.g. 'branch coverage'), then single important words."""
    words = words_of(text)
    pairs = Counter(f"{a} {b}" for a, b in zip(words, words[1:]) if a != b)
    phrases = [p for p, n in pairs.most_common() if n >= 2]
    singles = [w for w, _ in Counter(words).most_common(10) if len(w) > 4]
    return phrases + singles


# ===========================================================================
# PART 2: STRATEGY pattern - the common blueprint
# ===========================================================================
class AIEngine(ABC):
    """Blueprint that every engine must follow (an abstract class).
    A child class that forgets one of these methods cannot be created."""

    name = "base"

    @abstractmethod
    def generate_question(self, chunk_text: str, difficulty: str, avoid=()) -> str:
        """Return ONE question that can be answered from chunk_text only."""

    @abstractmethod
    def grade_answer(self, answer: str, chunk_text: str) -> dict:
        """Return {"score": 0-10, "verdict": ..., "reason": ...}."""


# ===========================================================================
# PART 3: STRATEGY pattern - engine number 1 (works offline, used now)
# ===========================================================================
class KeywordEngine(AIEngine):
    """Simple rule-based engine. It needs no internet and no API key."""

    name = "keyword"

    def generate_question(self, chunk_text: str, difficulty: str, avoid=()) -> str:
        # Choose a topic from the chunk that was not already asked in this exam
        used = " ".join(avoid).lower()
        options = [t for t in topics(chunk_text) if t not in used] or topics(chunk_text) or ["this section"]
        topic = options[0]

        # Wording depends on the difficulty chosen by the examiner
        if difficulty == "Easy":
            return f"According to the document, what is {topic}?"
        if difficulty == "Hard" and len(options) >= 2:
            return f"Compare {topic} with {options[1]}, using the points given in the document."
        return f"Explain {topic} as described in the document, and why it is important."

    def grade_answer(self, answer: str, chunk_text: str) -> dict:
        # An empty answer always gets zero
        if not answer.strip():
            return {"score": 0, "verdict": "Incorrect", "reason": "No answer was given."}

        # Compare the answer's words with the most important words of the chunk
        expected = keywords(chunk_text, 10)
        said = {stem(w) for w in words_of(answer)}
        matched = [k for k in expected if k in said]

        # 5 matching key points = full marks (10 / 10)
        score = min(10, round(10 * len(matched) / 5))

        # Turn the score into a verdict (change these numbers to be stricter)
        if score >= 7:
            verdict = "Correct"
        elif score >= 4:
            verdict = "Partially Correct"
        else:
            verdict = "Incorrect"

        # Short feedback sentence shown to the examiner and student
        missing = [k for k in expected if k not in said][:3]
        reason = ("Covered: " + ", ".join(matched[:5]) + ". ") if matched else ""
        if missing and score < 10:
            reason += "Could also mention: " + ", ".join(missing) + "."
        return {"score": score, "verdict": verdict, "reason": reason.strip()}


# ===========================================================================
# PART 4: STRATEGY pattern - engine number 2 (Gemini, connected later)
# ===========================================================================
class GeminiEngine(AIEngine):
    """Will use the Google Gemini API (free tier) for questions and grading.

    NOT CONNECTED YET: for now it uses the KeywordEngine inside, so the
    project keeps working. To connect Gemini later, replace the bodies of the
    two methods below with Gemini API calls. No other file needs to change.
    """

    name = "gemini"

    def __init__(self):
        self._fallback = KeywordEngine()

    def generate_question(self, chunk_text: str, difficulty: str, avoid=()) -> str:
        # TODO: send ONLY chunk_text to Gemini and ask for one question.
        return self._fallback.generate_question(chunk_text, difficulty, avoid)

    def grade_answer(self, answer: str, chunk_text: str) -> dict:
        # TODO: ask Gemini to compare the MEANING of the answer with chunk_text.
        return self._fallback.grade_answer(answer, chunk_text)


# ===========================================================================
# PART 5: FACTORY pattern - builds the right engine from a name
# ===========================================================================
class AIEngineFactory:
    """Factory: creates an engine object from its name."""

    # Menu of the engines we know. To add a new engine, add one line here.
    _engines = {
        "keyword": KeywordEngine,
        "gemini": GeminiEngine,
    }

    @classmethod
    def create(cls, name: str = None) -> AIEngine:
        # Use the given name, else the AI_ENGINE setting, else "keyword"
        name = (name or os.environ.get("AI_ENGINE", "keyword")).strip().lower()
        engine_class = cls._engines.get(name)
        if engine_class is None:
            # Unknown name: do not crash the server, use the safe default
            print(f"[ai_engine] Unknown engine '{name}', using 'keyword' instead.")
            engine_class = KeywordEngine
        return engine_class()


# ---------------------------------------------------------------------------
# The rest of the project calls get_engine() and never builds engines itself.
# The engine keeps no changing data, so it is safe to share between threads.
# ---------------------------------------------------------------------------
_engine = None


def get_engine() -> AIEngine:
    global _engine
    if _engine is None:
        _engine = AIEngineFactory.create()
    return _engine
