# Purpose of the project
VivaVoice replaces a manual viva (oral exam) with an AI voice examiner. Teachers often cannot give every student a fair one-to-one viva because it takes too long. VivaVoice asks the questions, listens to the answers, grades them and shows the proof from the document. It was made by Muhammad Farhan Khan (F24-BSSE-027) at Foundation University Islamabad as a semester project.

# Student steps from start to finish
A student registers with the Student role, logs in and types the exam code from the examiner on the dashboard. The exam room opens and reads each question aloud. The student presses the microphone, speaks the answer and submits it before the timer ends. After the last question the exam is finished. The result appears on the student dashboard once the examiner publishes it.

# Examiner steps from start to finish
An examiner registers with the Examiner role, opens Create Exam, uploads a document and chooses the settings. When the document is processed the exam becomes Active and has a code to share with students. The examiner can then open the exam, review every attempt, change scores, publish the results, close the exam or delete it.

# Exam status
An exam is Processing while the document is being read, then Active when students can join. It is Closed when the examiner stops new students from joining. It is Failed if the document could not be read or was too short, and the reason is shown.

# Documents and minimum length
Documents can be PDF, DOCX or TXT up to 20 MB (4 MB on the online version). The document must give at least 3 sections, which is about 360 words. A scanned PDF that contains only pictures has no readable text, so it fails. If a document is short, the number of questions is reduced to the number of sections.

# How chunks are made
The text of the document is split into sections called chunks of about 120 words. Sentences are normally not cut in half, and the last sentence of a chunk is repeated at the start of the next one so that ideas on the border are not lost.

# Embeddings and vectors
Every chunk is turned into a vector of 384 numbers that describes its meaning. This is done on the local computer by a small free model called bge-small-en-v1.5, which runs with onnxruntime on the CPU and does not need internet. Texts with a similar meaning have similar vectors.

# Vector database
The vectors are stored in the local MongoDB, inside the chunks collection next to the text. To search, VivaVoice loads the vectors of one exam into memory and compares all of them with the question using cosine similarity in NumPy. MongoDB's own vector search is not used because its search program is not available for Windows.

# How RAG is used in exams
RAG means Retrieval-Augmented Generation: first find the right text, then let the AI use only that text. When an exam starts, chunks about different topics are chosen for each student and one question is written from each chunk. When an answer is graded, the source chunk and the most related chunks of the same document are given to the AI, and the result page shows them.

# Different questions for each student
Every student gets a different random choice of sections, so two students normally do not get the same questions. This is fair and makes copying harder. A student can take each exam only once.

# Time limits and unanswered questions
The examiner sets the seconds for each answer, from 15 to 600. Practice Mode always gives 120 seconds. Each question is worth 10 marks. A question without an answer gets 0 marks.

# Typing instead of speaking
If the microphone is not available, the student can press Type instead and write the answer. The result page shows whether an answer was typed or spoken. The AI grader is told not to penalise small speech recognition mistakes.

# Groq and the language model
Groq is an online service that runs large language models very fast. VivaVoice uses it to write questions, grade answers and let Vivi answer questions about the project. The key is kept in a private .env file. If Groq is not reachable, an offline keyword engine writes and grades instead, so an exam never stops.

# Working without internet
Without internet the offline keyword engine makes the questions and grades. The database and the vector search are local and keep working. Speech recognition needs internet, so the student should use Type instead.

# Running VivaVoice
The easiest way is to double-click VivaVoice.exe in the project folder. It starts the server and opens the browser. MongoDB must be running. Developers can also run python -m uvicorn main:app --reload inside the backend folder and open http://localhost:8000.

# Online version
VivaVoice also runs online on Vercel with the database in MongoDB Atlas, so it works when the developer's laptop is off. There, uploads are limited to 4 MB, and documents and answers are processed before the page replies instead of in background threads. The first visit after a quiet time can be slower.

# Threads
Threads let slow work run in the background. One thread reads the uploaded document, one worker creates the vectors, four workers grade answers, one sends reset emails and the chatbot server gives each connected client its own thread.

# Sockets
The chatbot uses client-server sockets. The browser opens a WebSocket to FastAPI on port 8000. FastAPI connects as a TCP client to the chatbot server on port 9000, sends the question as one line of text and receives one line of JSON as the answer.

# Database collections
MongoDB has these collections: users, exams, chunks (text and vectors), attempts (questions, answers, scores and flags), faqs (fixed answers of Vivi), knowledge (project notes of Vivi with vectors) and password_resets.

# Unit tests
The project is tested with Python's unittest, which is similar to JUnit in Java. The tests use mock objects, so they do not need MongoDB, the internet or Groq. They are run with python -m unittest discover tests -v.

# What Vivi can and cannot do
Vivi is the assistant of VivaVoice and answers questions about how the project works. Vivi cannot see uploaded exam documents, exam questions, answers, scores or user accounts, so she cannot help anyone cheat. Vivi is not shown in the exam room.
