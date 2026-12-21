VIVAVOICE: A RAG-Grounded AI Voice Examiner
Semester Project by Muhammad Farhan Khan (F24-BSSE-027)
Foundation University Islamabad
=====================================================================
 
 
WHAT IS IN THIS FOLDER
---------------------------------------------------------------------
VivaVoice/
  frontend/                 All screens (plain HTML + CSS + a little JavaScript)
    index.html              Landing page
    login.html              Log in (with a "Forgot password?" link)
    register.html           Create account (Student or Examiner)
    forgot-password.html    Ask for a password reset link by email
    reset-password.html     Choose a new password (opened from the email link)
    examiner-dashboard.html Examiner home: stats + list of exams
    create-exam.html        Upload document + exam settings
    exam-details.html       Exam code, settings, student attempts, publish/close/delete
    result.html             Full result: answers, scores, feedback, source, override
    student-dashboard.html  Student home: join exam by code, my exams
    practice.html           Practice Mode: upload own report
    exam-room.html          The voice exam (question, mic, live transcript, timer)
    admin.html              Admin panel: users and system stats
    css/style.css           One stylesheet for every page (glass theme is the last block)
    js/app.js               Shared helpers (talking to the server, menu, login)
    js/exam-room.js         Voice exam logic (Web Speech API)
    js/chatbot.js           "Ask Vivi" chat widget (bottom-right corner, WebSocket)
 
  backend/                  Python server (FastAPI) + local MongoDB
    main.py                 All API routes + input validation, serves the frontend pages
    database.py             SINGLETON: the one connection to local MongoDB
    repositories.py         REPOSITORY: all database commands (Users, Exams, Chunks, Attempts, Resets)
    auth.py                 Password hashing (bcrypt) and login tokens (JWT)
    documents.py            Reads PDF/DOCX/TXT and splits it into chunks (RAG step 1)
    ai_engine.py            STRATEGY + FACTORY: KeywordEngine (offline) and GroqEngine (LLM)
    embeddings.py           RAG: turns text into vectors with a local AI model
    vector_store.py         RAG: vector database (saves + searches vectors in MongoDB)
    vivi_rag.py             RAG: how Vivi finds and writes her answers
    rag_setup.py            RAG: prepares everything in a background thread at startup
    knowledge.md            Project notes that Vivi may use (edit this to teach her more)
    models/                 The embedding model (65 MB, downloaded once, not on GitHub)
    config.py               Reads the secret settings from the .env file
    grader.py               THREADS: a pool of worker threads that grade answers
    ingestion.py            THREADS: a background thread that processes uploaded documents
    mailer.py               STRATEGY + FACTORY + THREAD: sends the password reset email
    chatbot_server.py       SOCKETS + THREADS: "Ask Vivi" FAQ server on its own port (9000)
    chatbot_client.py       SOCKETS: client that asks the chatbot server a question
    faqs.json               Starting FAQ questions/answers (copied into MongoDB once)
    requirements.txt        Python packages to install
 
  DEPLOY.txt                How to put the project online (Vercel + MongoDB Atlas)
  app.py, pyproject.toml, vercel.json, .python-version
                            Used by Vercel only
  VivaVoice.exe             Double-click to start the project and open the browser
  launcher/
    run_vivavoice.py        The program inside VivaVoice.exe
    build_exe.py            Builds VivaVoice.exe again
    vivavoice.ico           Its icon
 
  tests/                    Unit tests (Python unittest, like JUnit in Java)
    test_auth.py            Password rules, hashing, login tokens, roles
    test_documents.py       Reading files, splitting into chunks
    test_ai_engine.py       Keyword helpers, KeywordEngine, AIEngineFactory
    test_validation.py      Input checks + API calls (register, login)
    test_repositories.py    Database commands (MongoDB is mocked)
    test_rag.py             Vectors, search, question writing, grading, Vivi's RAG
    test_chatbot.py         FAQ matching + real socket client/server + WebSocket
 
  sample/
    Sample_Software_Testing_Chapter.docx   A test document to try the system
 
 
ONE-TIME SETUP (Windows)
---------------------------------------------------------------------
1. Install Python 3.10 or newer from https://www.python.org/downloads/
   IMPORTANT: tick "Add python.exe to PATH" on the first install screen.
 
2. Install MongoDB Community Server from
   https://www.mongodb.com/try/download/community
   - Choose "Complete" setup.
   - Keep "Install MongoDB as a Service" ticked (it then starts automatically).
   - Keep "Install MongoDB Compass" ticked (an app to SEE your database).
 
3. Open a terminal (Command Prompt) inside the "backend" folder and run:
 
       pip install -r requirements.txt
 
 
RUNNING THE PROJECT (every time)
---------------------------------------------------------------------
EASIEST: double-click VivaVoice.exe. The browser opens by itself after a few
seconds. Close the black window to stop. Python is not needed for this, but
MongoDB must be installed and running. Keep the .exe in this folder, because
it reads "backend", "frontend" and ".env" from here.
Build it again only after adding a new Python package:
       pip install pyinstaller
       python launcher/build_exe.py
 
OR FROM THE TERMINAL:
1. (If you use a conda environment) activate it first:
       conda activate <your-environment-name>
   Then open a terminal inside the "backend" folder and run:
 
       python -m uvicorn main:app --reload
 
2. Open Google Chrome (or Microsoft Edge) and go to:
 
       http://localhost:8000
 
3. To stop the server, press Ctrl + C in the terminal.
 
Default admin account (created automatically the first time):
       Email:    admin@vivavoice.local
       Password: Admin@123   (or your own ADMIN_PASSWORD from the .env file)
 
 
THE .env FILE (secret keys, stays on your laptop, never pushed to GitHub)
---------------------------------------------------------------------
Copy .env.example to a new file named exactly  .env  (in the project folder,
next to "backend" and "frontend") and fill in your free Groq key:
    GROQ_API_KEY=gsk_...your real key...
    AI_ENGINE=auto
Restart uvicorn. The terminal prints  "Active engine: groq"  when it works.
 - AI_ENGINE=auto     Groq if a real key exists, otherwise the offline engine
 - AI_ENGINE=keyword  always offline (no internet needed)
If Groq fails (no internet, wrong key, free limit reached) the exam is NOT
affected: that answer is graded by the offline keyword engine instead.
In MongoDB Compass each graded question shows "graded_by": "groq" or
"keyword (fallback)".


RAG AND THE VECTOR DATABASE (all local, except Groq)
---------------------------------------------------------------------
 1. Upload      the document is split into chunks of about 120 words
 2. Embedding   a small model on this computer (bge-small-en-v1.5) turns each
                chunk into 384 numbers that describe its meaning
 3. Store       text + vector are saved together in MongoDB ("chunks")
 4. Retrieve    the vectors of the exam are compared with the question
                (cosine similarity with NumPy, a few milliseconds)
 5. Generate    Groq writes questions, grades and Vivi's answers from ONLY the
                text that was found
 - First start: the model (65 MB) is downloaded one time into backend/models/.
   To do it by hand:  cd backend   then   python embeddings.py
 - Exams created earlier get their vectors automatically.
 - The terminal prints "[rag] Vector search is ready." when it is on. If the
   model or Groq is missing, the simple keyword methods are used instead.
 - Teach Vivi more: add a "# Title" and a text to backend/knowledge.md and
   restart. Never write passwords there, because Vivi repeats what it says.
 - Vivi never searches exam documents, so she cannot help anyone cheat.
 - MongoDB's own $vectorSearch is not used because it needs an extra program
   (mongot) that MongoDB does not make for Windows.


FORGOT PASSWORD
---------------------------------------------------------------------
Login page -> "Forgot password?" -> enter your email. The server creates a
one-time link that expires after 15 minutes.
 - DEMO MODE (default, no setup): the email is printed in the terminal
   where uvicorn is running and saved in backend/outbox/. Copy the link
   from there into the browser.
 - REAL EMAIL (optional, Gmail): create a Gmail "App password", then set
   these BEFORE starting uvicorn (PowerShell):
       $env:MAIL_MODE="smtp"
       $env:SMTP_USER="yourname@gmail.com"
       $env:SMTP_PASSWORD="your16letterapppassword"
   (Anaconda Prompt: use  set MAIL_MODE=smtp  and so on.)


DESIGN PATTERNS AND THREADS (for your viva)
---------------------------------------------------------------------
Singleton   database.py       one MongoDB connection for the whole server
Repository  repositories.py   database commands hidden behind simple methods
Strategy    ai_engine.py      KeywordEngine / GeminiEngine are interchangeable
Factory     ai_engine.py      AIEngineFactory builds the engine from a name
Facade      js/app.js         api() hides fetch, tokens and errors
Threads     ingestion.py      document processing in a background Thread
            vector_store.py   one worker that creates vectors
            grader.py         answers graded by a ThreadPoolExecutor (4 workers)
            mailer.py         reset emails sent in a background thread
            chatbot_server.py one thread per connected chatbot client
Sockets     chatbot_server.py TCP socket SERVER on port 9000 ("Ask Vivi")
            chatbot_client.py TCP socket CLIENT used by main.py (/ws/chat)


UNIT TESTS
---------------------------------------------------------------------
The tests use Python's built-in "unittest" (the Python version of JUnit).
Open a terminal in the PROJECT folder (the one with backend/ and tests/):
 
       python -m unittest discover tests -v
 
One file only:   python -m unittest tests.test_chatbot -v
MongoDB does not need to be running and no internet is used: the
database is mocked and Groq is never called. Every test should say "ok"
and the last line should be  OK.
 
 
"ASK VIVI" CHATBOT (client-server sockets)
---------------------------------------------------------------------
Click the round chat button in the bottom-right corner of any page (it is
hidden in the exam room so it cannot cover the mic). Vivi answers questions
about VivaVoice: known questions get FIXED answers saved in MongoDB, other
project questions are answered by Groq from backend/knowledge.md (RAG).
 
   Browser --WebSocket /ws/chat--> FastAPI (8000) --TCP socket--> chatbot server (9000)
 
 - The chatbot server starts automatically with uvicorn (background thread).
 - First start: the FAQs in backend/faqs.json are copied into the "faqs"
   collection. After that they are read from MongoDB, so you can edit them
   in Compass (restart uvicorn to load the changes). To start again from
   faqs.json, delete the "faqs" collection and restart.
 - Change the port with CHATBOT_PORT=9000 in the .env file.
 - Demo the sockets on their own, in two terminals inside "backend":
       python chatbot_server.py      (the server)
       python chatbot_client.py      (a client: type questions)
   (Stop uvicorn first, or set a different CHATBOT_PORT, because only one
   program can use port 9000.)
 
 
DEMO STEPS (good for showing your teacher)
---------------------------------------------------------------------
1. Register as an Examiner -> Create Exam -> upload
   sample/Sample_Software_Testing_Chapter.docx -> copy the exam code.
2. Log out. Register as a Student -> enter the exam code -> Start exam.
   Allow the microphone. The question is read aloud, then you answer by
   speaking. Your words appear in the live transcript. ("Type instead"
   works if the mic is not available.)
3. Log out. Log in as the Examiner -> View exam -> Review the attempt.
   You can see each answer, its score, the feedback and the exact source
   section from the document. Change a score with "Override score".
   Click "Publish results" so the student can see them.
4. Log in as the Student again -> View to see the published result.
5. Log in as Admin to see all users and system numbers.
 
 
SEEING THE DATA IN MONGODB
---------------------------------------------------------------------
Open MongoDB Compass -> connect to mongodb://localhost:27017
-> open the "vivavoice" database. It has these collections:
   users      examiners, students and the admin (passwords are hashed)
   password_resets   (created automatically) one-time reset links, stored as hashes
   exams      exam settings, exam code, document name
   chunks     the document split into small sections, each with its vector (RAG)
   knowledge  Vivi's project notes with their vectors
   attempts   each student's questions, answers, scores and flags
   faqs       the "Ask Vivi" chatbot questions and answers
   settings   the random key that signs the logins
   login_attempts   wrong logins of the last 10 minutes (deleted automatically)
 
 
IMPORTANT NOTES
---------------------------------------------------------------------
- AI: backend/ai_engine.py has two working engines. KeywordEngine uses
  simple keyword rules and works offline. GroqEngine sends ONLY the chunk
  of your document to a free LLM and asks for a question or a grade, so
  questions stay grounded in the document. When grading it also gets the most
  related chunks from the vector search.
- YOUR EXISTING DATA: the users and exams are stored in MongoDB on your
  laptop, not in this folder, so replacing the project folder does not
  delete them.
- VOICE: speech-to-text uses the browser's built-in Web Speech API. It
  works in Chrome and Edge and needs an internet connection. Text-to-speech
  works in all modern browsers.
- The microphone only works on http://localhost or https sites, so always
  open the project through http://localhost:8000.
 
 
COMMON PROBLEMS
---------------------------------------------------------------------
"Cannot connect to MongoDB"
    MongoDB is not running. Press Windows key, type "Services", find
    "MongoDB Server", right-click -> Start. Then run the server again.
 
"uvicorn is not recognized" or "pip is not recognized"
    Use: python -m pip install -r requirements.txt
    and: python -m uvicorn main:app --reload
 
Microphone does not work
    Click the lock icon next to the address bar -> allow Microphone,
    or use "Type instead" during the exam.
 