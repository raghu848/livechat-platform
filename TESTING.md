# How to test the Live Chat app

This guide takes you through testing the app by hand, step by step. No API keys or accounts are
needed. Everything runs on your own computer.

Tick each box `[x]` as you go. If something does not match the **Expected** line, write down
what you did and what you saw, and tell the team.

---

## 1. Setup (one time only)

You need **Docker Desktop** (Windows / Mac) or Docker Engine with the Compose plugin (Linux).
Check with `docker compose version`.

Open a terminal **inside the `chatbot` folder** (the one with `docker-compose.yml` in it).

## 2. Start the app

```bash
docker compose up
```

The first start takes a few minutes while images download and build. It is ready when you see
`api-1` and `api-2` report `Application startup complete`. Leave this terminal open. To stop
everything, press `Ctrl + C` (or run `docker compose down`).

| What | Address |
|---|---|
| Dashboard | http://localhost:8000 |
| Demo customer website | http://localhost:8001 |
| Emails sent by the app (Mailpit) | http://localhost:8025 |

### Logins

| Role  | Email             | Password   |
|-------|-------------------|------------|
| Admin | admin@example.com | admin12345 |
| Agent | agent@example.com | agent12345 |

> **Tip:** to be logged in as two people at once, use one normal window and one
> **incognito / private** window (or two different browsers).

### Start fresh any time

`docker compose down -v` deletes all data (the `-v` removes the database volume). The next
`docker compose up` creates the two logins above again.

---

## 3. Run the automated tests (2 minutes)

```bash
docker compose run --rm tests
```

**Expected:** the last line says `76 passed`.

The dashboard's tests run during `docker compose build dashboard` (the build fails if one fails). To
run them alone:

```bash
cd dashboard && npm ci && npm test
```

**Expected:** `Tests 6 passed (6)`.

---

## 4. Manual tests

Do them in order. Each one uses what the one before it set up.

### A. Login and roles

- [ ] Log in as **admin**. **Expected:** you see the tabs **Chats**, **Inboxes** and **Agents**.
- [ ] Log out, log in as **agent**. **Expected:** you see **Chats** and **Inboxes** only, no **Agents** tab.
- [ ] Log out. Log in as `agent@example.com` with a wrong password 5 times. **Expected:** after
      that it says "Too many wrong passwords. Try again in 15 minutes." (Wait 15 minutes, or try from another device, to clear
      this. Don't use the admin email here, or you lock yourself out.)

### B. Create an inbox (one inbox = one website)

Log in as **admin**.

- [ ] Go to **Inboxes**, then **+ New inbox**. Name it `Test Shop`. Leave the other values as they are.
- [ ] Tick **"Ask a few questions before the chat starts"** and add three questions:
  - `Name`: type **text**, tick **required**
  - `Email`: type **email**
  - `Topic`: type **dropdown**, options `Sales, Support`
- [ ] Click **Save**.
- [ ] **Expected:** the inbox card shows a `<script ...>` snippet and a **Copy snippet** button.

### C. Create agents

Still as **admin**, go to **Agents**.

- [ ] Click **+ New agent**. Create `Sam` (email `sam@example.com`, password `password123`),
      tick **Access to all inboxes**, then save.
- [ ] Create `Kim` the same way (`kim@example.com` / `password123`), but **do not** tick all
      inboxes. Instead, tick only `Test Shop`.
- [ ] Create `Outsider` (`out@example.com` / `password123`) with **no inboxes ticked**.
- [ ] **Expected:** each card shows the right access ("all inboxes", "Test Shop", "no inboxes").

### D. The chat widget on the demo website

- [ ] Edit `Test Shop` and add `http://localhost:8001` (the demo website) under **Allowed origins**. Save.
- [ ] On the `Test Shop` card, click **Open demo page**.
- [ ] **Expected:** a **"Chat with us"** button in the bottom-right corner.
- [ ] Click it. **Expected:** the form shows Name, Email and Topic.
- [ ] Click **Start chat** with Name empty. **Expected:** an error, and the chat does not start.
- [ ] Type `abc` as the email. **Expected:** an error about the email.
- [ ] Fill it in properly (use any email, e.g. `visitor@test.com`) and start the chat.
- [ ] Send `Hello, I need help`.
- [ ] **Expected:** in the dashboard **Chats** tab, the chat appears with the visitor's name, as
      **Unassigned** (admins see every chat but are never given chats automatically; that is test H).
      Open it: you see the message, the form answers, and visitor details (page, browser, start time).

### E. Live messaging

Put the dashboard and the demo page side by side.

- [ ] Reply from the dashboard. **Expected:** it appears in the widget at once, with no refresh.
- [ ] Reply from the widget. **Expected:** it appears in the dashboard at once.
- [ ] Start typing in the widget (don't send). **Expected:** the dashboard shows "Visitor is typing...".
- [ ] Start typing in the dashboard. **Expected:** the widget shows "Support is typing...".
- [ ] Open a different chat (or none) in the dashboard, then send 2 messages from the widget.
      **Expected:** a number badge (unread count) on that chat in the list. Refresh the page:
      the number is still there. Open the chat: the number goes away.

### F. Reload and network drop (no lost or doubled messages)

- [ ] Reload the demo page. **Expected:** the same chat comes back with all its messages, once each.
- [ ] In a second terminal run `docker compose stop api-1 api-2`. In the widget, send `sent while offline`.
      **Expected:** "Offline. Will retry...". Run `docker compose start api-1 api-2`.
      **Expected:** within a few seconds the message is sent, and it shows **once** in both the
      widget and the dashboard.

### G. Safety: code typed into the chat is shown as text

- [ ] Open the demo page in an **incognito window** (this makes you a new visitor). Use
      `<script>alert(1)</script>` as the **Name**, and send `<b>bold?</b><img src=x onerror=alert(2)>`
      as a message.
- [ ] **Expected:** no popup anywhere. The text shows exactly as typed, in both the widget and the dashboard.

### H. Round robin (chats shared fairly)

- [ ] As admin, **Resolve** every chat that is still open from the tests above. (Otherwise
      those waiting chats are handed out first and the count below is off.)
- [ ] Log in as **Sam** in one browser window and **Kim** in another. Set both to **Online**.
- [ ] Start 4 new chats from **incognito windows** (close and reopen the incognito window each
      time to be a new visitor).
- [ ] **Expected:** Sam and Kim get **2 chats each**, in turns (Sam, Kim, Sam, Kim or the other way).

### I. Nobody online means the chat waits

- [ ] Set Sam and Kim to **Offline**.
- [ ] Start a new chat. **Expected:** in the admin's Chats list it shows **Unassigned**.
- [ ] Set Kim to **Online**. **Expected:** the chat is given to Kim straight away.

### J. Max chats per agent

- [ ] As admin, edit Kim and set **Most chats at once** to `1`. Make sure Kim already has 1 open chat.
- [ ] Set Sam to **Offline**, Kim **Online**, then start a new chat.
- [ ] **Expected:** it stays **Unassigned** (Kim is full). Resolve one of Kim's chats:
      **Expected:** the waiting chat goes to Kim.

### K. Transfer

- [ ] As Sam, open one of Sam's chats. In **Transfer to...**, pick Kim, type a note, click **Transfer**.
- [ ] **Expected:** the chat moves from Sam's list to Kim's list without a refresh, and the timeline
      shows "Sam transferred the chat to Kim. Note: ...".
- [ ] As Kim, transfer the same chat to **Admin**. **Expected:** it works, and the event is shown.
- [ ] **Expected:** `Outsider` is **not** in the Transfer list (no access to this inbox).

### L. Inbox access (agents only see their own inboxes)

- [ ] As admin, create a second inbox `Other Shop`. Open its demo page and start a chat there.
- [ ] Log in as **Kim** (only has `Test Shop`). **Expected:** Kim does **not** see the
      `Other Shop` chat, in the list or live.
- [ ] Log in as **Sam** (all inboxes). **Expected:** Sam sees chats from both inboxes.
- [ ] Log in as **Outsider**. **Expected:** no chats at all.
- [ ] As admin, open a chat assigned to Kim and reply. **Expected:** it works, and the visitor gets it live.

### M. Status: open, pending, resolved

- [ ] Open a chat. Click **Mark pending**, then **Mark open**, then **Resolve**, then **Reopen**.
- [ ] **Expected:** each click adds **one** line to the timeline, e.g. "Admin resolved the chat".
- [ ] Resolve the chat again. From the widget, send a new message.
      **Expected:** the chat reopens by itself ("Reopened by a new message from the visitor").
- [ ] **Expected:** the visitor never sees these timeline lines in the widget.

### N. Transcript email (needs Mailpit running)

- [ ] Resolve a chat whose visitor gave an email in the form.
- [ ] **Expected:** within a few seconds, **one** email in Mailpit (http://localhost:8025) with the
      whole chat, and the timeline says "Transcript emailed to ...".
- [ ] Without Mailpit running, resolve another chat. **Expected:** the chat still resolves fine.
      The email is retried in the background, and after about 40 minutes the timeline says it failed.

### O. Pre-chat form changes show up at once

- [ ] As admin, edit `Test Shop`: move `Topic` to the top (↑), remove `Email`, add a **textarea**
      question, and save.
- [ ] Refresh the demo page in a new incognito window. **Expected:** the form matches the new questions.
- [ ] Untick **"Ask a few questions..."** and save. **Expected:** the widget starts the chat with no form.

### P. Disable an inbox

- [ ] Click **Disable** on `Test Shop`, then open its demo page in a new incognito window.
- [ ] **Expected:** no chat button. Click **Enable** to bring it back.

### Q. The widget on a different website (allowed origins)

This shows a real company can paste the snippet into their own site.

- [ ] Copy the `Test Shop` snippet (**Copy snippet**).
- [ ] Make a new folder anywhere (e.g. `C:\test-site` or `~/test-site`) with a file `index.html`:

  ```html
  <!DOCTYPE html>
  <html>
  <head>
    <title>Pretend company</title>
    <!-- paste the snippet here -->
  </head>
  <body><h1>Pretend company website</h1></body>
  </html>
  ```

- [ ] In that folder, run `py -m http.server 5500` (Windows) or `python3 -m http.server 5500` (Mac),
      then open http://localhost:5500.
- [ ] **Expected:** **no** chat button, because this website is not allowed yet. (Press F12, and
      the Console says "This website is not allowed to use this chat".)
- [ ] As admin, edit `Test Shop` and add `http://localhost:5500` on a new line under
      **Allowed origins**. Save, then refresh http://localhost:5500.
- [ ] **Expected:** the chat button appears and chatting works.

### R. Agent account changes

- [ ] As admin, **Deactivate** Kim. **Expected:** Kim's open chats move to another online agent
      (or become Unassigned). In Kim's window, any action now fails with "Not logged in", and
      Kim gets no new live messages.
- [ ] **Activate** Kim again, then **Delete** the `Outsider` account. **Expected:** it is gone from the list.
- [ ] Change Sam's password while Sam is logged in. **Expected:** Sam's old login stops working.

---

## 5. Common problems

| Problem | Fix |
|---|---|
| `docker-compose.yml` not found | You're in the wrong folder. `cd` into `chatbot`. |
| "port is already allocated" | Something else uses 8000, 8001 or 8025. Run `APP_PORT=9000 DEMO_PORT=9001 MAILPIT_PORT=9025 docker compose up` and use those ports. |
| No chat button on the page | Is the inbox enabled? Is the website's address in **Allowed origins**? Check the browser console (F12). |
| Widget keeps showing the old chat | Normal: it remembers you. Use an incognito window to be a new visitor. |
| New chats are not assigned | Is an agent set to **Online**, with access to that inbox, and under their chat limit? Is auto-assign on for the inbox? |
| Login locked | 5 wrong passwords lock that email from your address for 15 minutes. `docker compose restart redis` does **not** clear it (Redis keeps its data); wait, or log in from another address. |
| Weird old data | `docker compose down -v`, then `docker compose up`. |

## 6. Reporting a bug

Please include:

1. Which test (e.g. "K. Transfer").
2. What you did, step by step.
3. What you expected, and what actually happened.
4. A screenshot, plus any red error in the browser console (F12) or in `docker compose logs`.
