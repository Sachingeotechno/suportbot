"""Adapters map our normalized format to each provider's wire format (no network)."""

import json

import httpx

from app.llm import TextDelta, ToolCallEvent, ToolSpec, Usage, get_provider

TOOL = ToolSpec("search_knowledge", "Search docs", {"type": "object", "properties": {"query": {"type": "string"}}, "required": ["query"]})
HISTORY = [
    {"role": "user", "content": "OPD timings?"},
    {"role": "assistant", "content": "", "tool_calls": [{"id": "c1", "name": "search_knowledge", "args": {"query": "OPD timings"}, "meta": {"thought_signature": "sig-abc"}}]},
    {"role": "tool", "tool_call_id": "c1", "name": "search_knowledge", "content": {"results": [{"n": 1, "text": "9 to 2"}]}},
]


async def _collect(provider, **kw):
    return [e async for e in provider.chat(system="SYS", messages=HISTORY, tools=[TOOL], **kw)]


async def test_gemini_chat_streaming_tools_and_thought_signatures():
    seen = {}

    def handler(req: httpx.Request):
        seen["url"], seen["body"], seen["key"] = str(req.url), json.loads(req.content), req.headers["x-goog-api-key"]
        sse = (
            'data: {"candidates":[{"content":{"parts":[{"text":"OPD runs "}]}}]}\n\n'
            'data: {"candidates":[{"content":{"parts":[{"text":"9 to 2 [1]"},{"functionCall":{"name":"search_knowledge","args":{"query":"fee"}},"thoughtSignature":"sig-2"}]}}],'
            '"usageMetadata":{"promptTokenCount":50,"candidatesTokenCount":7}}\n\n'
        )
        return httpx.Response(200, text=sse, headers={"content-type": "text/event-stream"})

    p = get_provider("gemini", model="gemini-2.5-flash", api_key="k-123", client=httpx.AsyncClient(transport=httpx.MockTransport(handler)))
    events = await _collect(p, temperature=0.2, max_tokens=300)
    assert "streamGenerateContent?alt=sse" in seen["url"] and seen["key"] == "k-123"
    body = seen["body"]
    assert body["systemInstruction"]["parts"][0]["text"] == "SYS"
    assert body["tools"][0]["functionDeclarations"][0]["name"] == "search_knowledge"
    model_turn = body["contents"][1]
    assert model_turn["role"] == "model" and model_turn["parts"][0]["thoughtSignature"] == "sig-abc"
    assert body["contents"][2]["parts"][0]["functionResponse"]["name"] == "search_knowledge"
    assert body["generationConfig"] == {"temperature": 0.2, "maxOutputTokens": 300}

    texts = "".join(e.text for e in events if isinstance(e, TextDelta))
    calls = [e.call for e in events if isinstance(e, ToolCallEvent)]
    assert texts == "OPD runs 9 to 2 [1]"
    assert calls[0].name == "search_knowledge" and calls[0].meta == {"thought_signature": "sig-2"}
    assert events[-1] == Usage(50, 7)


async def test_gemini_embeddings_request_768_and_normalised():
    def handler(req: httpx.Request):
        body = json.loads(req.content)
        assert req.url.path.endswith(":batchEmbedContents")
        assert all(r["outputDimensionality"] == 768 and r["taskType"] == "RETRIEVAL_QUERY" for r in body["requests"])
        return httpx.Response(200, json={"embeddings": [{"values": [3.0, 4.0]} for _ in body["requests"]]})

    p = get_provider("gemini", model="gemini-embedding-001", api_key="k", client=httpx.AsyncClient(transport=httpx.MockTransport(handler)))
    vecs = await p.embed(["a", "b"], task="query")
    assert vecs == [[0.6, 0.8], [0.6, 0.8]]


async def test_gemini_http_errors_are_classified():
    p = get_provider("gemini", model="m", api_key="k", client=httpx.AsyncClient(transport=httpx.MockTransport(lambda r: httpx.Response(429, text="quota"))))
    from app.llm import LLMError

    try:
        await _collect(p)
    except LLMError as e:
        assert e.retryable and e.status == 429
    else:
        raise AssertionError("expected LLMError")


async def test_openai_mapping():
    def handler(req: httpx.Request):
        body = json.loads(req.content)
        assert body["messages"][0] == {"role": "system", "content": "SYS"}
        assert body["messages"][2]["tool_calls"][0]["function"]["name"] == "search_knowledge"
        assert body["messages"][3]["role"] == "tool" and body["messages"][3]["tool_call_id"] == "c1"
        assert body["tools"][0]["type"] == "function"
        return httpx.Response(200, json={"choices": [{"message": {"content": "9 to 2 [1]", "tool_calls": None}}], "usage": {"prompt_tokens": 10, "completion_tokens": 4}})

    p = get_provider("openai", model="gpt-x", api_key="k", client=httpx.AsyncClient(transport=httpx.MockTransport(handler)))
    events = await _collect(p)
    assert events == [TextDelta("9 to 2 [1]"), Usage(10, 4)]


async def test_anthropic_mapping():
    def handler(req: httpx.Request):
        body = json.loads(req.content)
        assert req.headers["anthropic-version"] == "2023-06-01" and body["system"] == "SYS"
        assert body["messages"][1]["content"][0]["type"] == "tool_use"
        assert body["messages"][2]["content"][0]["type"] == "tool_result" and body["messages"][2]["content"][0]["tool_use_id"] == "c1"
        assert body["tools"][0]["input_schema"]["required"] == ["query"]
        return httpx.Response(200, json={"content": [{"type": "tool_use", "id": "t9", "name": "search_knowledge", "input": {"query": "fee"}}], "usage": {"input_tokens": 12, "output_tokens": 3}})

    p = get_provider("anthropic", model="claude-sonnet-5-5", api_key="k", client=httpx.AsyncClient(transport=httpx.MockTransport(handler)))
    events = await _collect(p)
    assert isinstance(events[0], ToolCallEvent) and events[0].call.args == {"query": "fee"}
    assert events[1] == Usage(12, 3)
