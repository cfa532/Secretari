"""Provider streaming and usage accounting, independent of the WebSocket transport."""

import math
from contextlib import suppress
from datetime import datetime

import tiktoken

from runtime_config import MAX_TOKEN


class RequestRejected(ValueError):
    """A safe, user-facing request validation or allowance message."""


def split_text(text, model, max_tokens, overlap=50):
    try:
        encoding = tiktoken.encoding_for_model(model)
    except KeyError:
        encoding = tiktoken.get_encoding("cl100k_base")
    if max_tokens <= overlap:
        raise RequestRejected("The prompt is too long for the configured token budget")
    tokens = encoding.encode(text, disallowed_special=())
    if len(tokens) <= max_tokens:
        return [text]
    # Split at UTF-8 boundaries rather than independently decoding overlapping
    # token slices, which can replace multi-byte characters with U+FFFD.
    chunks = []
    start = 0
    while start < len(tokens):
        end = min(start + max_tokens, len(tokens))
        while end < len(tokens) and encoding.decode_single_token_bytes(tokens[end])[0] & 0xC0 == 0x80:
            end -= 1
        if end <= start:
            raise RequestRejected("Unable to split input within its token budget")
        chunks.append(encoding.decode(tokens[start:end], errors="strict"))
        if end == len(tokens):
            break
        next_start = max(start + 1, end - overlap)
        while next_start < end and encoding.decode_single_token_bytes(tokens[next_start])[0] & 0xC0 == 0x80:
            next_start += 1
        start = next_start
    return chunks


def check_allowance(user, settings, subscription):
    if not subscription and user.dollar_balance <= settings.minimum_balance:
        raise RequestRejected("Low balance. Please purchase consumable product or subscribe.")
    if subscription:
        now = datetime.now()
        previous = datetime.fromtimestamp(user.timestamp)
        usage = (user.monthly_usage or {}).get(str(now.month), 0) if (previous.year, previous.month) == (now.year, now.month) else 0
        if usage >= settings.monthly_limit:
            raise RequestRejected("Monthly max expense exceeded. Purchase consumable product if necessary.")


async def stream_completion(runtime, payload, username, request_id, settings):
    # Import only after lifespan configuration has read process credentials.
    import litellm

    provider = payload.parameters.llm
    model = settings.model
    model_string = model if provider == "openai" or model.startswith(provider + "/") else f"{provider}/{model}"
    kwargs = {"api_key": settings.openai_api_key} if provider == "openai" else {}
    if provider == "openai":
        kwargs["custom_llm_provider"] = "openai"
        kwargs["stream_options"] = {"include_usage": True}
        if model.startswith(("gpt-3.5", "gpt-4")):
            kwargs["temperature"] = payload.parameters.temperature
        elif settings.reasoning_effort:
            kwargs["reasoning_effort"] = settings.reasoning_effort
    else:
        kwargs["temperature"] = payload.parameters.temperature
    try:
        encoding = tiktoken.encoding_for_model(model)
    except KeyError:
        encoding = tiktoken.get_encoding("cl100k_base")
    budget = int(MAX_TOKEN.get(model, 4096) * 3 / 4) - len(encoding.encode(payload.input.prompt, disallowed_special=())) - 2
    chunks = split_text(payload.input.rawtext, model, budget)
    answer = ""
    for index, text in enumerate(chunks):
        user = await runtime.storage_call("get_active_user", username)
        if user is None:
            raise RequestRejected("User not found. Please re-login.")
        check_allowance(user, settings, payload.input.subscription)
        messages = [{"role": "user", "content": payload.input.prompt + "\n\n" + text}]
        collected = []
        billed = None
        stream = await litellm.acompletion(
            model=model_string, messages=messages,
            stream=True, timeout=120, **kwargs,
        )
        try:
            async for chunk in stream:
                collected.append(chunk)
                content = chunk.choices[0].delta.content if chunk.choices else None
                if content:
                    answer += content
                    yield {"type": "stream", "data": content}
        finally:
            # Release provider connections on success, client disconnect, and errors.
            with suppress(Exception):
                await stream.aclose()
            if collected:
                response = litellm.stream_chunk_builder(chunks=collected, messages=messages)
                if response is None or response.usage is None:
                    raise RuntimeError("Provider usage is unavailable")
                usage = response.usage
                cost = None
                try:
                    cost = litellm.completion_cost(completion_response=response)
                    if cost is None or not math.isfinite(cost) or cost < 0:
                        cost = None
                        raise RuntimeError("Provider cost is unavailable")
                    billed = await runtime.storage_call("bookkeeping", cost, usage.total_tokens, user)
                finally:
                    # Preserve known provider usage even if pricing or billing fails.
                    await runtime.audit_call(
                        "completion", request_id, index, response.id,
                        usage.prompt_tokens, usage.completion_tokens,
                        cost, billed["cost"] if billed is not None else None,
                    )
        if billed is None:
            raise RuntimeError("Provider returned an empty response")
        yield {"type": "result", "answer": answer, "tokens": billed["tokens"], "cost": billed["cost"], "eof": index == len(chunks) - 1}
