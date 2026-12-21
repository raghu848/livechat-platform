import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { throttled } from "../live.js";
import { mergeTimeline } from "../components/ChatPane.jsx";
import Chats from "../components/Chats.jsx";
import { InboxEditor } from "../components/Inboxes.jsx";

afterEach(() => { cleanup(); vi.restoreAllMocks(); });

const reply = (data, status = 200) => Promise.resolve(new Response(JSON.stringify(data), { status }));
const noLive = { subscribe: () => () => {}, send: () => {} };

describe("timeline", () => {
  it("shows a message once even if it arrives live and again in a re-sync", () => {
    const m = { id: "a1", body: "hi", sender: "visitor", created_at: 1, seq: 1 };
    const once = mergeTimeline([], [m]);
    expect(mergeTimeline(once, [m, { id: 7, text: "Assigned", created_at: 2 }])).toHaveLength(2);
  });

  it("keeps messages and events in time order", () => {
    const t = mergeTimeline([], [
      { id: 2, text: "Resolved", created_at: 5 },
      { id: "b", body: "second", created_at: 3, seq: 2 },
      { id: "a", body: "first", created_at: 3, seq: 1 },
    ]);
    expect(t.map((x) => x.body || x.text)).toEqual(["first", "second", "Resolved"]);
  });
});

describe("throttled list refresh", () => {
  it("runs at most once per gap however many events arrive", async () => {
    vi.useFakeTimers();
    const fn = vi.fn(() => Promise.resolve());
    const call = throttled(fn, 2000);
    for (let i = 0; i < 100; i++) call();
    await vi.advanceTimersByTimeAsync(1999);
    expect(fn).toHaveBeenCalledTimes(1);
    await vi.advanceTimersByTimeAsync(10);
    expect(fn).toHaveBeenCalledTimes(2);
    vi.useRealTimers();
  });
});

describe("chat list", () => {
  it("renders a visitor's name as text, never as HTML", async () => {
    const evil = '<img src=x onerror="window.hacked=1">';
    vi.spyOn(globalThis, "fetch").mockImplementation((url) => (String(url).startsWith("/api/inboxes")
      ? reply([])
      : reply([{ id: "1234567890", inbox: "Shop", assignee: null, status: "open", unread: 3,
        answers: [{ label: "Name", value: evil }] }])));
    const { container } = render(<Chats me={{ id: 1, role: "admin" }} live={noLive} />);
    await screen.findByText(evil);
    expect(container.querySelector("img")).toBeNull();
    expect(screen.getByText("3")).toBeTruthy(); // unread badge
  });

  it("asks the server for the chosen filters", async () => {
    const fetch = vi.spyOn(globalThis, "fetch").mockImplementation((url) => reply(String(url).startsWith("/api/inboxes")
      ? [{ id: 4, name: "Shop" }] : []));
    render(<Chats me={{ id: 1, role: "agent" }} live={noLive} />);
    await screen.findByText("No chats here yet.");
    await userEvent.selectOptions(screen.getByLabelText("Scope"), "mine");
    await userEvent.selectOptions(screen.getByLabelText("Status"), "pending");
    await waitFor(() => expect(fetch.mock.calls.map((c) => c[0])).toContain("/api/conversations?scope=mine&status=pending"));
  });
});

describe("pre-chat form builder", () => {
  it("sends questions in the order shown, with dropdown options", async () => {
    const fetch = vi.spyOn(globalThis, "fetch").mockImplementation(() => reply({}, 201));
    const done = vi.fn();
    render(<InboxEditor box={null} onDone={done} />);
    const user = userEvent.setup();
    await user.type(screen.getAllByRole("textbox")[0], "Shop");
    await user.type(screen.getByPlaceholderText("https://shop.example.com"), "https://shop.example.com");
    await user.click(screen.getByText("+ Add question"));
    await user.click(screen.getByText("+ Add question"));
    const [first, second] = screen.getAllByLabelText("Question");
    await user.type(first, "Email");
    await user.type(second, "Topic");
    await user.selectOptions(screen.getAllByLabelText("Answer type")[1], "dropdown");
    await user.type(screen.getByPlaceholderText("Options, comma separated"), "Sales, Support");
    await user.click(screen.getAllByLabelText("Move up")[1]);
    await user.click(screen.getByText("Save"));
    await waitFor(() => expect(done).toHaveBeenCalled());
    const body = JSON.parse(fetch.mock.calls[0][1].body);
    expect(body.form.map((f) => f.label)).toEqual(["Topic", "Email"]);
    expect(body.form[0]).toMatchObject({ type: "dropdown", options: ["Sales", " Support"] });
  });
});
