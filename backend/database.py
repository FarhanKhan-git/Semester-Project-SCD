"""
database.py
Connects to the LOCAL MongoDB server running on your laptop.

MongoDB stores data as "documents" (like JSON objects) inside "collections"
(like tables). VivaVoice uses 4 collections:

    users     -> examiners, students and admins
    exams     -> exam settings + the uploaded document's name
    chunks    -> small pieces of the uploaded document (used for questions)
    attempts  -> one student's exam: questions, answers, scores, flags

DESIGN PATTERN: SINGLETON
-------------------------
The Database class below can only ever have ONE object. Every time any file
writes Database(), it gets the same object and therefore the same connection.
This avoids opening many connections to MongoDB.
"""

from pymongo import MongoClient

import config   # loads the .env file (MONGO_URL)

# ---------- Settings (change these if your MongoDB is somewhere else) ----------
# Default address of MongoDB when installed on your own computer.
MONGO_URL = config.get_setting("MONGO_URL") or "mongodb://localhost:27017"
DATABASE_NAME = "vivavoice"


class Database:
    """Singleton: holds the one and only connection to MongoDB."""

    _instance = None   # the single object is stored here after the first call

    def __new__(cls):
        # __new__ runs every time Database() is written.
        # Only the first call creates the connection; later calls reuse it.
        if cls._instance is None:
            instance = super().__new__(cls)
            # Give up after 3 seconds if MongoDB is not running, instead of waiting forever
            # (a cloud database needs more time for the first connection)
            wait = 15000 if MONGO_URL.startswith("mongodb+srv") else 3000
            instance.client = MongoClient(MONGO_URL, serverSelectionTimeoutMS=wait)
            instance.db = instance.client[DATABASE_NAME]
            cls._instance = instance
        return cls._instance

    def collection(self, name: str):
        """Return one collection (table) by name, e.g. collection("users")."""
        return self.db[name]


def to_json(doc):
    """MongoDB uses a special ObjectId for _id. Convert it to a normal string
    so it can be sent to the browser as JSON."""
    if doc is None:
        return None
    doc = dict(doc)
    doc["id"] = str(doc.pop("_id"))
    for key, value in doc.items():
        if type(value).__name__ == "ObjectId":
            doc[key] = str(value)
    return doc
