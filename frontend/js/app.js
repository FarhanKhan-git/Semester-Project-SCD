/* =========================================================================
   app.js : small helper functions used by every page.
   - api()          sends a request to the Python server
   - requireLogin() sends the user to the login page if not logged in
   - buildSidebar() draws the left menu for the user's role

   DESIGN PATTERN: FACADE
   api() hides all the details of fetch(), headers, tokens and error handling
   behind one simple call. Every page just writes:  await api("/api/exams")

   MAP OF THIS FILE: 1 Saving the login | 2 Talking to the server | 3 Page
   protection | 4 Left menu | 5 Display helpers | 6 Show/hide password
   ========================================================================= */
 
// ---------- 1. Saving the login in the browser ----------
// localStorage keeps the token and user even after the page is closed.
function saveLogin(data) {
  localStorage.setItem("vv_token", data.token);
  localStorage.setItem("vv_user", JSON.stringify(data.user));
}
 
// Returns the logged-in user (name, email, role) or null
function getUser() {
  const text = localStorage.getItem("vv_user");
  return text ? JSON.parse(text) : null;
}
 
// Forget the login and go back to the login page
function logout() {
  localStorage.removeItem("vv_token");
  localStorage.removeItem("vv_user");
  window.location.href = "login.html";
}
 
// Each role has its own home page
function homePage(role) {
  if (role === "examiner") return "examiner-dashboard.html";
  if (role === "admin") return "admin.html";
  return "student-dashboard.html";
}
 
// ---------- 2. Talking to the server ----------
// Example: const exams = await api("/api/exams");
// Example: await api("/api/login", { method: "POST", body: { email, password } });
async function api(path, options = {}) {
  const settings = { method: options.method || "GET", headers: {} };
  const token = localStorage.getItem("vv_token");
  if (token) settings.headers["Authorization"] = "Bearer " + token;
 
  if (options.form) {
    settings.body = options.form;                 // FormData (file uploads)
  } else if (options.body) {
    settings.headers["Content-Type"] = "application/json";
    settings.body = JSON.stringify(options.body);
  }
 
  const response = await fetch(path, settings);
  if (response.status === 401 && !path.includes("/login")) {
    logout();
    return;
  }
  const data = await response.json().catch(() => ({}));
  if (!response.ok) throw new Error(data.detail || "Something went wrong. Please try again.");
  return data;
}
 
// The largest upload the server accepts, in MB (it is smaller on the online version).
// Also writes it into the element with id "maxSize" on the upload pages.
let maxFileMb = 20;
async function loadUploadLimit() {
  try { maxFileMb = (await api("/api/limits")).max_file_mb || maxFileMb; } catch (error) { /* keep 20 */ }
  const label = document.getElementById("maxSize");
  if (label) label.textContent = maxFileMb + " MB";
}

// ---------- 3. Page protection ----------
// Call at the top of every page. Pass the role that is allowed to see the page.
function requireLogin(role) {
  const user = getUser();
  if (!user) {
    window.location.href = "login.html";
    return null;
  }
  if (role && user.role !== role) {
    window.location.href = homePage(user.role);
    return null;
  }
  return user;
}
 
// ---------- 4. Left menu ----------
// To add a new menu link, add one ["page.html", "Label"] pair to the right role below.
function buildSidebar(activePage) {
  const user = getUser();
  const menus = {
    examiner: [["examiner-dashboard.html", "Dashboard"], ["create-exam.html", "Create Exam"]],
    student: [["student-dashboard.html", "Dashboard"], ["practice.html", "Practice Mode"]],
    admin: [["admin.html", "Admin Panel"]],
  };
  const links = menus[user.role]
    .map(([page, label]) => `<a href="${page}" class="${page === activePage ? "active" : ""}">${label}</a>`)
    .join("");
 
  document.getElementById("sidebar").innerHTML = `
    <a class="logo" href="${homePage(user.role)}">
      <div class="wave"><span></span><span></span><span></span><span></span><span></span></div>VivaVoice
    </a>
    <div class="menu">
      <div class="menu-title">Menu</div>
      ${links}
    </div>
    <div class="user-box">
      <div class="name">${escapeHtml(user.name)}</div>
      <div class="role">${user.role}</div>
      <button class="btn btn-sm" onclick="logout()">Log out</button>
    </div>`;
}
 
// ---------- 5. Small display helpers ----------
// Make text safe to put inside HTML (stops users injecting HTML code)
function escapeHtml(text) {
  const div = document.createElement("div");
  div.textContent = text == null ? "" : String(text);
  return div.innerHTML;
}
 
// Turn a server date into e.g. "13 Nov 2026, 17:15"
function formatDate(isoText) {
  const d = new Date(isoText + (isoText.endsWith("Z") ? "" : "Z"));
  return d.toLocaleDateString("en-GB", { day: "numeric", month: "short", year: "numeric" }) +
    ", " + d.toLocaleTimeString("en-GB", { hour: "2-digit", minute: "2-digit" });
}
 
// Coloured label. To change a colour, edit the word after the status name below.
function badge(text) {
  const colours = {
    "Active": "green", "Completed": "green", "Correct": "green", "Published": "green",
    "In Progress": "amber", "Partially Correct": "amber", "Awaiting Results": "amber", "Medium": "amber",
    "Closed": "grey", "Easy": "green", "Hard": "red", "Incorrect": "red",
    "Processing": "amber", "Failed": "red",
  };
  return `<span class="badge badge-${colours[text] || "grey"}">${escapeHtml(text)}</span>`;
}
 
// Score as a whole-number percentage
function percent(score, max) {
  return max ? Math.round((score / max) * 100) : 0;
}
 
// Show a red (error) or green (success) message box
function showMessage(elementId, text, type = "error") {
  const box = document.getElementById(elementId);
  box.className = "alert alert-" + type;
  box.textContent = text;
}
 
// Copy the exam code to the clipboard
function copyCode(code) {
  navigator.clipboard.writeText(code);
  alert("Exam code " + code + " copied. Share it with your students.");
}
 
// ---------- 6. Show / hide password (eye button) ----------
const EYE_OPEN = '<svg viewBox="0 0 24 24" width="20" height="20" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M1 12s4-7 11-7 11 7 11 7-4 7-11 7S1 12 1 12z"/><circle cx="12" cy="12" r="3"/></svg>';
const EYE_CLOSED = '<svg viewBox="0 0 24 24" width="20" height="20" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M17.94 17.94A10.07 10.07 0 0 1 12 19c-7 0-11-7-11-7a18.45 18.45 0 0 1 5.06-5.94"/><path d="M9.9 4.24A9.12 9.12 0 0 1 12 4c7 0 11 8 11 8a18.5 18.5 0 0 1-2.16 3.19"/><path d="M14.12 14.12a3 3 0 1 1-4.24-4.24"/><line x1="1" y1="1" x2="23" y2="23"/></svg>';
 
function togglePassword(button) {
  const input = button.previousElementSibling;   // the password box next to the button
  const showing = input.type === "text";
  input.type = showing ? "password" : "text";
  button.innerHTML = showing ? EYE_OPEN : EYE_CLOSED;
  button.title = showing ? "Show password" : "Hide password";
  button.setAttribute("aria-label", button.title);
}
 
// Draw the eye icon on every password toggle when the page loads
document.querySelectorAll(".pw-toggle").forEach((button) => { button.innerHTML = EYE_OPEN; });