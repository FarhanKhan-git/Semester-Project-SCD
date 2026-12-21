"""
chatbot_server.py
SOCKETS (server side): the "Ask Vivi" FAQ chatbot server.

WHAT IT DOES
------------
Vivi answers questions about VivaVoice. Known questions get FIXED answers from
MongoDB (the "faqs" collection, filled from faqs.json the first time). When the
website runs, vivi_rag.py adds the RAG part: search by meaning and answers
written by Groq. FaqBot below is the simple version that always works.

HOW THE PARTS TALK TO EACH OTHER
--------------------------------
    Browser chat widget --WebSocket--> FastAPI (port 8000) --TCP socket--> THIS server (port 9000)
       (js/chatbot.js)                  acts as the CLIENT                  finds the answer
                                        (chatbot_client.py)

A browser cannot open a raw TCP socket, so FastAPI sits in the middle: it
receives the question from the page and forwards it to this server as a
socket CLIENT.

THE PROTOCOL (the "language" the client and server speak)
---------------------------------------------------------
    client -> server : one line of UTF-8 text ending with "\n"  (the question)
    server -> client : one line of JSON ending with "\n"        (the answer)
                       {"answer": "...", "question": "...", "suggestions": [...]}
One connection can ask many questions, one line at a time.

THREADS
-------
    * The server itself runs in a background thread (it does not block FastAPI).
    * Every client that connects gets ITS OWN thread, so many people can chat
      at the same time.

Run it on its own (optional, for a demo):   python chatbot_server.py
Normally main.py starts it automatically when uvicorn starts.
"""

import json
import os
import re
import socket
import threading
from pathlib import Path

import config   # loads the .env file (CHATBOT_HOST / CHATBOT_PORT)

# ---------- Settings (change in the .env file) ----------
HOST = config.get_setting("CHATBOT_HOST", "127.0.0.1")
PORT = int(config.get_setting("CHATBOT_PORT", "9000") or 9000)
FAQ_FILE = Path(__file__).resolve().parent / "faqs.json"
MAX_QUESTION_CHARS = 300   # longer questions are cut to this length
BOT_NAME = "Vivi"

# Small words that say nothing about the topic ("how do i ...")
STOP_WORDS = set("""
a an the and or but if is are was were be been am do does did can could will would
should i me my you your we our it its this that to of in on at by for with from as
how what when where why who which there please tell about know want need get
""".split())
GREETINGS = {"hi", "hello", "hey", "salam", "assalam", "assalamualaikum", "aoa", "hii", "start"}
THANKS = {"thanks", "thank", "thx", "shukriya", "ok", "okay", "great", "nice", "bye"}


# ===========================================================================
# PART 1: Loading the FAQs
# ===========================================================================
def load_faq_file(path: Path = FAQ_FILE):
    """Read the starting FAQs from faqs.json."""
    return json.loads(path.read_text(encoding="utf-8"))


def seed_faqs(repo, path: Path = FAQ_FILE) -> int:
    """Fill the MongoDB "faqs" collection from faqs.json, but ONLY when it is
    empty (so FAQs you edit in Compass are never overwritten). Returns how
    many FAQs were added."""
    if repo.count() > 0:
        return 0
    faqs = [dict(faq, order=i) for i, faq in enumerate(load_faq_file(path))]
    for faq in faqs:
        faq.pop("old_answer", None)
    repo.insert_many(faqs)
    return len(faqs)


def update_old_answers(repo, path: Path = FAQ_FILE):
    """Some answers in faqs.json were rewritten ("old_answer" is the earlier text).
    Update them in MongoDB too, but never an answer that you edited yourself."""
    for faq in load_faq_file(path):
        if "old_answer" in faq:
            repo.replace_answer(faq["question"], faq["old_answer"], faq["answer"])


def load_faqs_from_database():
    """Read the FAQs from MongoDB. If MongoDB is not reachable, use faqs.json
    so the chatbot still answers."""
    try:
        from repositories import faq_repo
        faqs = faq_repo.list_all()
        if faqs:
            return faqs
    except Exception as error:
        print(f"[chatbot] Could not read FAQs from MongoDB ({error}), using faqs.json")
    return load_faq_file()


# ===========================================================================
# PART 2: Finding the best answer (no AI, simple keyword matching)
# ===========================================================================
def stem(word: str) -> str:
    """'grading', 'graded', 'grades' -> 'grad' so they all match."""
    for ending in ("ing", "ed", "es", "s"):
        if word.endswith(ending) and len(word) - len(ending) >= 3:
            return word[: -len(ending)]
    return word


def words_of(text: str):
    """Meaningful lowercase words of a text."""
    return [w for w in re.findall(r"[a-z0-9]+", (text or "").lower()) if w not in STOP_WORDS]


class FaqBot:
    """Holds the FAQs and picks the best one for a question."""

    def __init__(self, faqs: list):
        self.faqs = faqs
        # Prepare the stems of each FAQ once, so answering is fast
        self._keyword_stems = [{stem(k.lower()) for k in faq.get("keywords", [])} for faq in faqs]
        self._question_stems = [{stem(w) for w in words_of(faq["question"])} for faq in faqs]

    def suggestions(self, skip: str = None, count: int = 3):
        """A few example questions to show as clickable buttons."""
        return [f["question"] for f in self.faqs if f["question"] != skip][:count]

    def score(self, index: int, said: set) -> float:
        """How well FAQ number `index` matches the words of the question.
        A keyword match counts 1, a word from the FAQ question counts 0.5."""
        return len(said & self._keyword_stems[index]) + 0.5 * len(said & self._question_stems[index])

    @staticmethod
    def small_talk(question: str):
        """Return "greeting", "thanks" or None (a real question)."""
        words = set(re.findall(r"[a-z]+", question.lower()))
        if not question or (words and words <= GREETINGS | STOP_WORDS):
            return "greeting"
        if words and words <= THANKS | STOP_WORDS:
            return "thanks"
        return None

    def find_answer(self, question: str) -> dict:
        """Return {"answer", "question", "suggestions"} for the user's question."""
        question = (question or "").strip()[:MAX_QUESTION_CHARS]
        said = {stem(w) for w in words_of(question)}

        # 1. Greetings and thanks get a friendly fixed reply
        kind = self.small_talk(question)
        if kind == "greeting":
            return {"answer": f"Hi, I'm {BOT_NAME}, the VivaVoice assistant! Ask me anything about the project, "
                              "or tap one of the questions below.",
                    "question": None, "suggestions": self.suggestions()}
        if kind == "thanks":
            return {"answer": "You're welcome! Ask me anything else about VivaVoice.",
                    "question": None, "suggestions": self.suggestions()}

        # 2. Pick the FAQ with the highest score
        best_index, best_score = None, 0
        for index in range(len(self.faqs)):
            value = self.score(index, said)
            if value > best_score:
                best_index, best_score = index, value

        # 3. Not related enough to anything we know
        if best_index is None or best_score < 1:
            return {"answer": f"Sorry, I can only answer questions about VivaVoice. Try one of these:",
                    "question": None, "suggestions": self.suggestions(count=4)}

        faq = self.faqs[best_index]
        return {"answer": faq["answer"], "question": faq["question"],
                "suggestions": self.suggestions(skip=faq["question"])}


# ===========================================================================
# PART 3: The socket server (one thread per client)
# ===========================================================================
class ChatbotServer:
    """A TCP socket server. start() runs it in a background thread."""

    def __init__(self, bot: FaqBot, host: str = HOST, port: int = PORT):
        self.bot = bot
        self.host = host
        self.port = port
        self._socket = None
        self._running = False

    def start(self) -> bool:
        """Open the port and start accepting clients in a background thread.
        Returns False if the port is already in use."""
        server = socket.socket(socket.AF_INET, socket.SOCK_STREAM)   # TCP socket
        if os.name != "nt":
            # Linux/Mac: allow restarting quickly on the same port.
            # (Not on Windows, where this would let two servers share one port.)
            server.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            server.bind((self.host, self.port))
        except OSError as error:
            server.close()
            print(f"[chatbot] Port {self.port} is busy ({error}). Is the chatbot server already running?")
            return False
        server.listen()                      # start waiting for clients
        self.port = server.getsockname()[1]  # the real port (useful when port 0 = "any free port")
        self._socket = server
        self._running = True
        threading.Thread(target=self._accept_loop, name="chatbot-server", daemon=True).start()
        print(f"[chatbot] {BOT_NAME} is listening on {self.host}:{self.port} ({len(self.bot.faqs)} FAQs)")
        return True

    def stop(self):
        self._running = False
        if self._socket:
            self._socket.close()

    def _accept_loop(self):
        """Wait for clients. Each new client gets its own thread."""
        while self._running:
            try:
                client, address = self._socket.accept()
            except OSError:
                break   # the server socket was closed by stop()
            threading.Thread(target=self._handle_client, args=(client,),
                             name=f"chatbot-client-{address[1]}", daemon=True).start()

    def _handle_client(self, client: socket.socket):
        """Read one question per line and send back one JSON answer per line."""
        with client, client.makefile("r", encoding="utf-8", newline="\n") as reader:
            for line in reader:                                    # stops when the client disconnects
                reply = self.bot.find_answer(line.strip())
                try:
                    client.sendall((json.dumps(reply) + "\n").encode("utf-8"))
                except OSError:
                    break


# ---------------------------------------------------------------------------
# Used by main.py: start the chatbot when the website starts
# ---------------------------------------------------------------------------
_server = None


def start_chatbot_server():
    """Load the FAQs from MongoDB and start the socket server (only once)."""
    global _server
    if _server is None:
        _server = ChatbotServer(FaqBot(load_faqs_from_database()))
        if not _server.start():
            _server = None
    return _server


def current_server():
    """The running server, or None (its port was busy)."""
    return _server


if __name__ == "__main__":
    # Run on its own:  python chatbot_server.py   (stop with Ctrl + C)
    try:
        from repositories import faq_repo
        seed_faqs(faq_repo)
    except Exception as error:
        print(f"[chatbot] MongoDB not available ({error}), using faqs.json")
    if start_chatbot_server():
        try:
            threading.Event().wait()
        except KeyboardInterrupt:
            print("\n[chatbot] Stopped.")
