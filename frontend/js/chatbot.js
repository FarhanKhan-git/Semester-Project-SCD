/* =========================================================================
   chatbot.js : the "Ask Vivi" FAQ chatbot (bottom-right corner).

   Add it to a page with ONE line before </body>:
       <script src="js/chatbot.js"></script>

   HOW IT WORKS
     1. Draws a floating button (with an "Ask Vivi" bubble) and a chat panel.
     2. When the panel is opened it connects a WebSocket to /ws/chat.
     3. Each question is sent over the WebSocket. The Python server passes it
        to the chatbot SOCKET SERVER (port 9000), which finds the fixed answer
        saved in MongoDB, and the answer comes back here.

   MAP OF THIS FILE: 1 Building the widget | 2 Showing messages |
   3 Talking to the server (WebSocket) | 4 Buttons and keyboard
   ========================================================================= */
(function () {
  const BOT_NAME = "Vivi";

  // The icon: a speech bubble with a sound wave inside (voice + chat = VivaVoice)
  const ICON = `
    <svg viewBox="0 0 48 48" width="30" height="30" aria-hidden="true">
      <path d="M8 10a6 6 0 0 1 6-6h20a6 6 0 0 1 6 6v16a6 6 0 0 1-6 6H22l-9 8v-8h1a6 6 0 0 1-6-6z"
            fill="currentColor" opacity="0.18"/>
      <path d="M8 10a6 6 0 0 1 6-6h20a6 6 0 0 1 6 6v16a6 6 0 0 1-6 6H22l-9 8v-8h1a6 6 0 0 1-6-6z"
            fill="none" stroke="currentColor" stroke-width="2.6" stroke-linejoin="round"/>
      <g stroke="currentColor" stroke-width="2.8" stroke-linecap="round">
        <line x1="16" y1="15" x2="16" y2="21"/><line x1="21" y1="11" x2="21" y2="25"/>
        <line x1="26" y1="13" x2="26" y2="23"/><line x1="31" y1="16" x2="31" y2="20"/>
      </g>
    </svg>`;

  // ---------- 1. Building the widget ----------
  const root = document.createElement("div");
  root.className = "vivi";
  root.innerHTML = `
    <div class="vivi-bubble" id="viviBubble">Ask ${BOT_NAME} <span>👋</span></div>
    <button class="vivi-launcher" id="viviLauncher" aria-label="Ask ${BOT_NAME}, the VivaVoice assistant">
      ${ICON}<span class="vivi-dot"></span>
    </button>
    <section class="vivi-panel" id="viviPanel" aria-label="Ask ${BOT_NAME} chat" hidden>
      <header class="vivi-head">
        <div class="vivi-avatar">${ICON}</div>
        <div><strong>Ask ${BOT_NAME}</strong><small id="viviStatus">Connecting...</small></div>
        <button class="vivi-close" id="viviClose" aria-label="Close chat">&times;</button>
      </header>
      <div class="vivi-messages" id="viviMessages"></div>
      <div class="vivi-chips" id="viviChips"></div>
      <form class="vivi-form" id="viviForm">
        <input id="viviInput" type="text" maxlength="300" autocomplete="off"
               placeholder="Ask about VivaVoice..." aria-label="Your question">
        <button type="submit" aria-label="Send">&#10148;</button>
      </form>
    </section>`;
  document.body.appendChild(root);

  const $ = (id) => document.getElementById(id);
  const panel = $("viviPanel"), messages = $("viviMessages"), chips = $("viviChips");
  const input = $("viviInput"), statusText = $("viviStatus");

  // ---------- 2. Showing messages ----------
  function addMessage(text, who) {
    const div = document.createElement("div");
    div.className = "vivi-msg vivi-" + who;
    div.textContent = text;            // textContent (not innerHTML) so no HTML can be injected
    messages.appendChild(div);
    messages.scrollTop = messages.scrollHeight;
    return div;
  }

  function showSuggestions(list) {
    chips.innerHTML = "";
    (list || []).forEach((question) => {
      const chip = document.createElement("button");
      chip.type = "button";
      chip.className = "vivi-chip";
      chip.textContent = question;
      chip.onclick = () => send(question);
      chips.appendChild(chip);
    });
  }

  // ---------- 3. Talking to the server (WebSocket) ----------
  let socket = null;
  let typing = null;      // the "..." message shown while waiting
  const waiting = [];     // questions typed before the connection was ready

  function connect() {
    if (socket && socket.readyState <= 1) return;     // already connecting or open
    const protocol = location.protocol === "https:" ? "wss://" : "ws://";
    socket = new WebSocket(protocol + location.host + "/ws/chat");

    socket.onopen = () => {
      statusText.textContent = "Online · FAQ assistant";
      root.classList.add("vivi-online");
      if (!messages.children.length) waiting.unshift("hello");   // first open: ask for the welcome
      while (waiting.length) socket.send(waiting.shift());
    };

    socket.onmessage = (event) => {
      if (typing) { typing.remove(); typing = null; }
      const reply = JSON.parse(event.data);
      addMessage(reply.answer, "bot");
      showSuggestions(reply.suggestions);
    };

    socket.onclose = () => {
      // The online version closes a quiet chat after some minutes. send() connects again.
      statusText.textContent = "Paused · ask to continue";
      root.classList.remove("vivi-online");
      if (typing) { typing.remove(); typing = null; addMessage("Vivi is offline right now. Please try again.", "bot"); }
    };
  }

  function send(text) {
    text = (text || "").trim();
    if (!text) return;
    addMessage(text, "user");
    showSuggestions([]);
    if (!typing) typing = addMessage("...", "bot vivi-typing");
    if (socket && socket.readyState === WebSocket.OPEN) socket.send(text);
    else { waiting.push(text); connect(); }
  }

  // ---------- 4. Buttons and keyboard ----------
  function toggle(open) {
    panel.hidden = !open;
    root.classList.toggle("vivi-open", open);
    if (open) { connect(); input.focus(); }
    else if (socket && !typing) socket.close();     // nobody is chatting: free the connection
  }

  $("viviLauncher").onclick = () => toggle(panel.hidden);
  $("viviBubble").onclick = () => toggle(true);
  $("viviClose").onclick = () => toggle(false);
  $("viviForm").onsubmit = (event) => {
    event.preventDefault();
    send(input.value);
    input.value = "";
  };
  document.addEventListener("keydown", (event) => {
    if (event.key === "Escape" && !panel.hidden) toggle(false);
  });
})();
