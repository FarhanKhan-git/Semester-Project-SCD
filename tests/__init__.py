"""
VivaVoice unit tests (Python's built-in "unittest", the Python version of JUnit).

    JUnit (Java)                 unittest (Python)
    ------------                 -----------------
    class FooTest                class FooTest(unittest.TestCase)
    @Test void testX()           def test_x(self)
    @BeforeEach / @AfterEach     setUp() / tearDown()
    @BeforeAll / @AfterAll       setUpClass() / tearDownClass()
    assertEquals(a, b)           self.assertEqual(a, b)
    assertThrows(E, ...)         with self.assertRaises(E): ...
    Mockito                      unittest.mock (patch, MagicMock)

RUN ALL TESTS (from the project folder, the one that holds backend/ and tests/):

    python -m unittest discover tests -v

Run one file:    python -m unittest tests.test_chatbot -v

MongoDB does NOT need to be running and no internet is used: the database
is replaced with mock objects, and Groq is never called.
"""

import atexit
import contextlib
import io
import os
import sys
import warnings
from pathlib import Path

# FastAPI's TestClient prints a notice about a future library change ("httpx2").
# It is not about our code, so hide that one message.
warnings.filterwarnings("ignore", message=".*httpx.*starlette.testclient.*")

# Let the tests "import auth", "import main" ... exactly like the backend files do
BACKEND = Path(__file__).resolve().parent.parent / "backend"
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

# Tests must never send real emails or call the Groq LLM
os.environ["AI_ENGINE"] = "keyword"
os.environ["MAIL_MODE"] = "console"


def quiet():
    """Hide the [info] lines the backend prints, so the test output stays clean:
        with tests.quiet():
            ...code that prints...
    """
    return contextlib.redirect_stdout(io.StringIO())


def _close_database():
    """Close the one MongoDB connection (Singleton) when the tests finish,
    otherwise Python warns "Unclosed MongoClient" on exit."""
    database = sys.modules.get("database")
    if database and database.Database._instance is not None:
        database.Database._instance.client.close()


atexit.register(_close_database)
