"""
rag_setup.py
Gets the RAG parts ready when the server starts. It runs in a background
thread, so the website opens immediately. Until it is finished (or if it
fails) everything still works with the simple keyword methods.
"""

import chatbot_server
import embeddings
from ai_engine import AIEngineFactory
from repositories import knowledge_repo
from vector_store import vector_store
from vivi_rag import RagBot


def prepare():
    try:
        embeddings.download_model()       # does nothing if it is already on this computer
        embeddings.get_embedder()

        # Vivi gets her own engine, so many chat questions can never pause the exam grading
        server = chatbot_server.current_server()
        if server:
            server.bot = RagBot(chatbot_server.load_faqs_from_database(), knowledge_repo, AIEngineFactory.create())

        vector_store.index_old_exams()
        print("[rag] Vector search is ready.")
    except Exception as error:
        print(f"[rag] Vector search is off ({error}). VivaVoice works without it.")
