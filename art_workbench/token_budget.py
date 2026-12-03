"""Offline token estimates; only an explicitly configured window is a limit."""
from __future__ import annotations

import base64
from functools import lru_cache
import gzip
import hashlib
import json
import math
from pathlib import Path

from .errors import WorkbenchError


def validate_budget(defaults):
    for field in ("context_tokens", "output_tokens"):
        value = defaults.get(field)
        if value is not None and (type(value) is not int or not 1 <= value <= 2_147_483_647):
            raise WorkbenchError(422, "invalid_model_budget", "上下文窗口和回复上限须为正整数 token 数；留空沿用服务端设置。")
    window, output = defaults.get("context_tokens"), defaults.get("output_tokens")
    if window is not None and (window < 1024 or output is not None and output >= window):
        raise WorkbenchError(422, "invalid_model_budget", "上下文窗口至少 1024 token，回复上限须小于该窗口。")
    return window, output


@lru_cache(maxsize=1)
def encoder():
    # Do not call get_encoding(): its first use can download a vocabulary.
    # The pinned public vocabulary, configuration and MIT notice ship locally.
    import tiktoken
    folder = Path(__file__).parent / "data/tokenizer"
    config = json.loads((folder / "o200k_base.json").read_bytes())
    raw = gzip.decompress((folder / "o200k_base.tiktoken.gz").read_bytes())
    if hashlib.sha256(raw).hexdigest() != config["source_sha256"]:
        raise WorkbenchError(409, "tokenizer_data_invalid", "本地分词表校验失败，请修复应用文件后再继续。")
    ranks = {base64.b64decode(token): int(rank) for token, rank in (line.split() for line in raw.splitlines())}
    return tiktoken.Encoding(name=config["name"], pat_str=config["pat_str"],
                             mergeable_ranks=ranks, special_tokens=config["special_tokens"])


def count_text(text):
    # A BPE estimate of the serialized payload, not exact provider billing.
    # Special-token-looking user text must stay ordinary text.
    return len(encoder().encode_ordinary(text))


def estimate(text, media_count, defaults):
    window, output = validate_budget(defaults)
    text_tokens = count_text(text)
    media_tokens = media_count * 2048
    margin = math.ceil((window if window is not None else text_tokens + media_tokens) * .1)
    reserved = output or 0
    total = text_tokens + media_tokens + reserved + margin
    return {
        "context_limit": window, "configured_window": window is not None,
        "limit_source": "connection_settings" if window is not None else "unknown",
        "estimate_kind": "tiktoken-o200k_base-estimate",
        "text_bytes": len(text.encode("utf-8")), "estimated_text_tokens": text_tokens,
        "estimated_media_tokens": media_tokens, "estimated_input_tokens": text_tokens + media_tokens,
        "estimated_units": total, "output_reserved": reserved, "configured_output": output is not None,
        "safety_margin": margin,
        "required_inputs_fit": total <= window if window is not None else None,
        "note": "本地分词估算；服务端实际分词和窗口为准。未配置窗口时不以猜测值拦截。",
    }
