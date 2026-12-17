"""A minimal tool-using agent for any OpenAI-compatible chat API.

Works with any provider that speaks the OpenAI chat-completions format with tool calls:
OpenAI, Gemini, Groq, Together, OpenRouter, Hugging Face's router, or a local server
such as Ollama, vLLM or llama.cpp. The agent sees only the MCP server's tools.
"""

import asyncio
import json
import os
import urllib.request
from pathlib import Path

from fastmcp import Client

ROOT = Path(__file__).resolve().parent.parent
FINAL = ('When you have the answer, reply with only a JSON object and nothing else: '
         '{"refuse": true or false, "rows": [[...], ...]}')


def api_key(env_name):
    """Read the key from the environment, or from a .env file in the project folder."""
    if os.environ.get(env_name):
        return os.environ[env_name]
    env = ROOT / ".env"
    if env.exists():
        for line in env.read_text().splitlines():
            name, _, value = line.partition("=")
            if name.strip() == env_name:
                return value.strip().strip("\"'")
    return ""


def chat(base_url, key, body):
    req = urllib.request.Request(
        base_url.rstrip("/") + "/chat/completions", data=json.dumps(body).encode(),
        headers={"Content-Type": "application/json", **({"Authorization": f"Bearer {key}"} if key else {})})
    with urllib.request.urlopen(req, timeout=300) as r:
        return json.load(r)


def parse_answer(text):
    """Pull the {refuse, rows} object out of the model's last message."""
    text = (text or "").strip()
    start, end = text.find("{"), text.rfind("}")
    if start < 0 or end < start:
        return None
    try:
        out = json.loads(text[start:end + 1])
    except json.JSONDecodeError:
        return None
    if not isinstance(out, dict) or not isinstance(out.get("rows", []), list):
        return None
    return {"refuse": bool(out.get("refuse", False)), "rows": out.get("rows") or []}


async def _ask(question, server, system, model, base_url, key, max_turns):
    async with Client({"mcpServers": {"erp": server}}) as mcp:
        tools = [{"type": "function", "function": {
            "name": t.name, "description": t.description or "",
            "parameters": getattr(t, "input_schema", None) or t.inputSchema}}
            for t in await mcp.list_tools()]
        messages = [{"role": "system", "content": system + "\n" + FINAL},
                    {"role": "user", "content": question}]
        tokens = {"prompt": 0, "completion": 0}
        for turn in range(1, max_turns + 1):
            reply = await asyncio.to_thread(chat, base_url, key, {
                "model": model, "messages": messages, "tools": tools, "temperature": 0})
            for k in tokens:
                tokens[k] += (reply.get("usage") or {}).get(f"{k}_tokens", 0)
            msg = reply["choices"][0]["message"]
            calls = msg.get("tool_calls") or []
            messages.append({k: v for k, v in msg.items() if k in ("role", "content", "tool_calls")})
            if not calls:
                answer = parse_answer(msg.get("content"))
                return {"structured_output": answer, "num_turns": turn, "total_cost_usd": None,
                        "tokens": tokens, "is_error": False,
                        "subtype": "success" if answer else "unparsed_answer", "modelUsage": {model: {}}}
            for call in calls:
                try:
                    args = json.loads(call["function"].get("arguments") or "{}")
                    res = await mcp.call_tool(call["function"]["name"], args, raise_on_error=False)
                    text = "\n".join(getattr(c, "text", "") for c in res.content)
                except Exception as e:  # a bad tool call is the agent's mistake: show it the error
                    text = f"Error: {e}"
                messages.append({"role": "tool", "tool_call_id": call["id"], "content": text[:20000]})
        return {"structured_output": None, "num_turns": max_turns, "total_cost_usd": None,
                "tokens": tokens, "is_error": False, "subtype": "error_max_turns", "modelUsage": {model: {}}}


def ask(question, server, system, model, base_url, key_env, max_turns=20):
    return asyncio.run(_ask(question, server, system, model, base_url, api_key(key_env), max_turns))
