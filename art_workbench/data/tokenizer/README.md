# Offline token estimate data

The vocabulary and configuration are from OpenAI tiktoken 0.14.0, under the
MIT notice in LICENSE. The original vocabulary is losslessly gzip-compressed
with a deterministic timestamp; it is checked against the official SHA-256
before loading. Source URL and checksum are in o200k_base.json.

The runtime constructs the documented `tiktoken.Encoding` directly from these
local files. It never downloads a tokenizer or contacts a token-counting API.
User strings, including special-token-like text, are encoded as ordinary text.

This is an o200k_base estimate of the serialized text, with separate media and
safety allowances. It is not a claim about any provider's exact tokenizer,
billing, or model context window. Only the connection's explicitly configured
context_tokens imposes a local context limit; otherwise capacity remains
unknown and is checked by the provider.

References: [tiktoken](https://github.com/openai/tiktoken),
[fixed package](https://pypi.org/project/tiktoken/0.14.0/).
