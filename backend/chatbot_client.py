"""
chatbot_client.py
SOCKETS (client side): connects to the "Ask Vivi" chatbot server.

main.py uses ask() to forward the browser's question to chatbot_server.py.
You can also run this file on its own to chat with Vivi in the terminal,
which is a nice way to show the client-server sockets in a demo:

    python chatbot_client.py

Steps a socket client follows:
    1. create a socket and CONNECT to the server's host + port
    2. SEND the question (one line of text)
    3. RECEIVE the answer (one line of JSON)
    4. CLOSE the connection
"""

import json
import socket

from chatbot_server import HOST, MAX_QUESTION_CHARS, PORT

TIMEOUT_SECONDS = 35   # Groq can need a moment (its own limits are shorter than this)


def ask(question: str, host: str = HOST, port: int = PORT, timeout: float = TIMEOUT_SECONDS) -> dict:
    """Send one question to the chatbot server and return its answer (a dict).
    Raises OSError if the server is not running."""
    # Newlines would split the question into two messages, so replace them
    question = " ".join((question or "").split())[:MAX_QUESTION_CHARS]

    with socket.create_connection((host, port), timeout=timeout) as connection:   # 1. connect
        connection.sendall((question + "\n").encode("utf-8"))                    # 2. send
        with connection.makefile("r", encoding="utf-8") as reader:
            line = reader.readline()                                             # 3. receive
    if not line:
        raise OSError("The chatbot server closed the connection.")
    return json.loads(line)                                                      # 4. closed by "with"


if __name__ == "__main__":
    print(f"Connected to Vivi at {HOST}:{PORT}. Type a question (empty line to quit).")
    while True:
        text = input("\nYou: ").strip()
        if not text:
            break
        try:
            reply = ask(text)
        except OSError as error:
            print("Could not reach the chatbot server:", error)
            break
        print("Vivi:", reply["answer"])
        for suggestion in reply.get("suggestions", []):
            print("   -", suggestion)
