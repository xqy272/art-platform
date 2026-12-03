"""Decode a complete model response before exposing any tool calls."""
from __future__ import annotations

import json
import re

from .errors import WorkbenchError


def incomplete():
    return WorkbenchError(502, "provider_incomplete", "模型回复中断，未执行不完整的工具调用。")


def invalid():
    return WorkbenchError(502, "invalid_model_tool_calls", "模型的工具调用标识、顺序或参数无效，整批工具未执行。")


def object_pairs(pairs):
    result = {}
    for k, v in pairs:
        if k in result:
            raise ValueError("duplicate key")
        result[k] = v
    return result


def bad_number(_):
    raise ValueError("non-finite number")


def parse_object(raw):
    return json.loads(raw, object_pairs_hook=object_pairs, parse_constant=bad_number)


def decode_response(protocol, result, *, replay=False):
    if not isinstance(result, dict):
        raise incomplete()
    calls, text = [], ""
    continuation = []
    if protocol == "chat_completions":
        choices = result.get("choices")
        if not isinstance(choices, list) or len(choices) != 1 or not isinstance(choices[0], dict):
            raise incomplete()
        choice = choices[0]
        reason = choice.get("finish_reason")
        if reason not in ("stop", "tool_calls") and not (replay and reason is None):
            raise incomplete()
        message = choice.get("message")
        if not isinstance(message, dict):
            raise incomplete()
        text = message.get("content") or ""
        continuation = [message]
        raw_calls = message.get("tool_calls", [])
        if not isinstance(raw_calls, list) or (reason == "tool_calls" and not raw_calls) or (reason == "stop" and raw_calls):
            raise invalid()
        for raw in raw_calls:
            if not isinstance(raw, dict) or raw.get("type", "function") != "function" or not isinstance(raw.get("function"), dict):
                raise invalid()
            calls.append({**raw["function"], "call_id": raw.get("id")})
    elif protocol == "json_stdio":
        text = result.get("text", "")
        calls = result.get("tool_calls", [])
        continuation = [{"role": "assistant", "content": text}]
    else:
        output = result.get("output")
        if result.get("error") or result.get("incomplete_details") or result.get("status") not in (None, "completed"):
            raise incomplete()
        if not isinstance(output, list):
            raise incomplete()
        for item in output:
            if not isinstance(item, dict):
                raise incomplete()
            kind = item.get("type")
            if kind == "function_call":
                if item.get("status", "completed") != "completed":
                    raise incomplete()
                calls.append(item)
            elif kind == "message":
                parts = item.get("content")
                if not isinstance(parts, list) or item.get("status", "completed") != "completed":
                    raise incomplete()
                for part in parts:
                    if not isinstance(part, dict):
                        raise incomplete()
                    if part.get("type") in ("output_text", "refusal"):
                        value = part.get("text", part.get("refusal"))
                        if not isinstance(value, str):
                            raise incomplete()
                        text += ("\n" if text else "") + value
            elif kind != "reasoning":
                raise WorkbenchError(502, "unsupported_model_action", "模型返回了未开放的执行类型，未执行。")
        continuation = output
    if not isinstance(text, str) or not isinstance(calls, list) or len(calls) > 12:
        raise invalid()
    checked, ids = [], set()
    for call in calls:
        if not isinstance(call, dict):
            raise invalid()
        identifier, name = call.get("call_id"), call.get("name")
        if (not isinstance(identifier, str) or not identifier.strip() or len(identifier) > 256 or identifier in ids
                or not isinstance(name, str) or not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]{0,63}", name)):
            raise invalid()
        raw = call.get("arguments")
        try:
            args = parse_object(raw) if isinstance(raw, str) and len(raw) <= 128_000 else raw if protocol == "json_stdio" else None
        except (ValueError, RecursionError):
            raise invalid() from None
        if not isinstance(args, dict):
            raise invalid()
        ids.add(identifier)
        checked.append((identifier, name, args))
    return text, checked, continuation


def sse_frames(response):
    total, lines = 0, []
    for line in response:
        total += len(line)
        if total > 48_000_000 or len(line) > 8_000_000:
            raise WorkbenchError(502, "provider_response_too_large", "模型返回超出接收上限。")
        if line.rstrip(b"\r\n"):
            if line.startswith(b"data:"):
                lines.append(line[5:].lstrip(b" ").rstrip(b"\r\n"))
            continue
        if lines:
            yield b"\n".join(lines)
            lines.clear()
    if lines:
        raise incomplete()


def read_responses_stream(response, on_event):
    final, response_id, last_seq = None, None, -1
    items = {}
    for raw in sse_frames(response):
        if raw == b"[DONE]":
            break
        value = parse_object(raw)
        if on_event:
            on_event({"type": "wire.trace", "event": value})
        if not isinstance(value, dict) or final is not None:
            raise invalid()
        kind = value.get("type")
        if "sequence_number" in value:
            seq = value["sequence_number"]
            if type(seq) is not int or seq <= last_seq:
                raise invalid()
            last_seq = seq
        if kind in ("response.failed", "response.incomplete", "error"):
            raise incomplete()
        if kind in ("response.created", "response.completed"):
            packet = value.get("response")
            if not isinstance(packet, dict) or (response_id is not None and packet.get("id") != response_id):
                raise incomplete()
            response_id = packet.get("id")
            if kind == "response.completed":
                final = packet
        elif kind in ("response.output_item.added", "response.output_item.done"):
            item = value.get("item")
            if not isinstance(item, dict):
                raise invalid()
            if item.get("type") == "function_call":
                identifier = item.get("id")
                index = value.get("output_index")
                if not isinstance(identifier, str) or not identifier or type(index) is not int or index < 0:
                    raise invalid()
                if kind.endswith("added"):
                    if identifier in items or any(index == v["index"] for v in items.values()):
                        raise invalid()
                    items[identifier] = {"index": index, "args": item.get("arguments", ""),
                                         "name": item.get("name"), "call_id": item.get("call_id"), "done": False}
                    if not isinstance(items[identifier]["args"], str):
                        raise invalid()
                else:
                    tracked = items.get(identifier)
                    if not tracked or tracked["done"] or index != tracked["index"]:
                        raise invalid()
                    arguments = item.get("arguments")
                    if tracked["args"] and tracked["args"] != arguments:
                        raise invalid()
                    if item.get("call_id") != tracked["call_id"] or item.get("name") != tracked["name"]:
                        raise invalid()
                    tracked.update(args=arguments, done=True)
        elif kind in ("response.function_call_arguments.delta", "response.function_call_arguments.done"):
            tracked = items.get(value.get("item_id"))
            if not tracked or tracked["done"] or value.get("output_index") != tracked["index"]:
                raise invalid()
            if kind.endswith(".delta"):
                delta = value.get("delta")
                if not isinstance(delta, str) or len(tracked["args"]) + len(delta) > 128_000:
                    raise invalid()
                tracked["args"] += delta
            elif tracked["args"] and tracked["args"] != value.get("arguments"):
                raise invalid()
            else:
                tracked["args"] = value.get("arguments")
                if not isinstance(tracked["args"], str):
                    raise invalid()
        if on_event:
            on_event(value)
    if final is None:
        raise incomplete()
    _, _, output = decode_response("responses", final)
    for identifier, item in items.items():
        index = item["index"]
        final_item = output[index] if index < len(output) else {}
        if (final_item.get("id") != identifier or final_item.get("call_id") != item["call_id"]
                or final_item.get("name") != item["name"]
                or (item["args"] and final_item.get("arguments") != item["args"])):
            raise invalid()
    return final


def read_chat_stream(response, on_event):
    provider_id, reason, done, usage = None, None, False, {}
    calls, text = {}, []
    for raw in sse_frames(response):
        if raw == b"[DONE]":
            done = True
            break
        packet = parse_object(raw)
        if on_event:
            on_event({"type": "wire.trace", "event": packet})
        if not isinstance(packet, dict) or packet.get("error"):
            raise incomplete()
        identifier = packet.get("id")
        if identifier:
            if not isinstance(identifier, str) or (provider_id and provider_id != identifier):
                raise invalid()
            if not provider_id and on_event:
                on_event({"type": "response.created", "response": {"id": identifier}})
            provider_id = identifier
        if isinstance(packet.get("usage"), dict):
            usage = packet["usage"]
        choices = packet.get("choices")
        if not isinstance(choices, list) or len(choices) > 1:
            raise incomplete()
        if not choices:
            continue
        choice = choices[0]
        if reason or not isinstance(choice, dict) or choice.get("index", 0) != 0:
            raise invalid()
        delta = choice.get("delta") or {}
        if not isinstance(delta, dict):
            raise invalid()
        if fragment := delta.get("content"):
            if not isinstance(fragment, str):
                raise invalid()
            text.append(fragment)
            if on_event:
                on_event({"type": "response.output_text.delta", "delta": fragment})
        for element in delta.get("tool_calls", []):
            index = element.get("index") if isinstance(element, dict) else None
            if type(index) is not int or not 0 <= index < 12 or element.get("type", "function") != "function":
                raise invalid()
            call = calls.setdefault(index, {"id": None, "type": "function", "function": {"name": "", "arguments": ""}})
            if "id" in element:
                if call["id"] is not None or not isinstance(element["id"], str):
                    raise invalid()
                call["id"] = element["id"]
            fn = element.get("function", {})
            if not isinstance(fn, dict):
                raise invalid()
            for key in ("name", "arguments"):
                fragment = fn.get(key, "")
                if not isinstance(fragment, str) or len(call["function"][key]) + len(fragment) > 128_000:
                    raise invalid()
                call["function"][key] += fragment
        reason = choice.get("finish_reason")
    if not done or reason not in ("stop", "tool_calls"):
        raise incomplete()
    if sorted(calls) != list(range(len(calls))):
        raise invalid()
    message = {"role": "assistant", "content": "".join(text)}
    if calls:
        message["tool_calls"] = [calls[i] for i in range(len(calls))]
    result = {"id": provider_id, "usage": usage, "choices": [{"finish_reason": reason, "message": message}]}
    if on_event:
        on_event({"type": "wire.complete", "response": result})
    decode_response("chat_completions", result)
    return result
