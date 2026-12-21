import { parseSse } from "./sse";

describe("parseSse", () => {
  it("parses complete events and keeps the partial remainder", () => {
    const { messages, rest } = parseSse(
      'retry: 3000\n\nid: 4\nevent: status\ndata: {"state":"idle"}\n\n: keep-alive\n\nid: 5\nevent: patch_ready\ndata: {"pat',
    );
    expect(messages).toEqual([{ id: 4, event: "status", data: '{"state":"idle"}' }]);
    expect(rest).toBe('id: 5\nevent: patch_ready\ndata: {"pat');
  });

  it("joins multi-line data and handles CRLF", () => {
    const { messages } = parseSse(
      "id: 9\r\nevent: assistant_message\r\ndata: line one\r\ndata: line two\r\n\r\n",
    );
    expect(messages).toEqual([{ id: 9, event: "assistant_message", data: "line one\nline two" }]);
  });
});
