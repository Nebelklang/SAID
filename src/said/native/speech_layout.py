"""Private sidecars for a pinned Drama 3 speech.cpp checkpoint. Weights stay in place."""
import json
import struct


def _metadata(path):
    # This reader only processes the digest-verified catalogue format.
    with path.open("rb") as stream:
        def read(size):
            if size > (64 << 20) - stream.tell():
                raise ValueError("invalid_speech_header")
            data = stream.read(size)
            if len(data) != size:
                raise ValueError("invalid_speech_header")
            return data

        def number(width=4):
            return int.from_bytes(read(width), "little")

        def text():
            return read(number(8)).decode("utf8")

        def value(kind):
            if kind == 8:
                return text()
            if kind == 9:
                item, count = number(), number(8)
                if item == 9 or count > 300000:
                    raise ValueError("invalid_speech_array")
                return [value(item) for _ in range(count)]
            if kind >= 13:
                raise ValueError("invalid_speech_type")
            fmt = "<" + "BbHhIif?xxQqd"[kind]
            return struct.unpack(fmt, read(struct.calcsize(fmt)))[0]

        if read(4) != b"GGUF" or number() != 3 or number(8) != 1531:
            raise ValueError("unsupported_speech_layout")
        count = number(8)
        if count > 256:
            raise ValueError("invalid_speech_header")
        return {text(): value(number()) for _ in range(count)}


def prepare(model, directory, source_spec):
    meta = _metadata(model)
    if (meta["general.architecture"] != "drama3" or meta["speech.sample_rate"] != 44100
            or meta["drama3.output.token_ids"] != [248046, *range(248099, 252195)]
            or meta["drama3.codec.hop_length"] != 2048):
        raise ValueError("unsupported_speech_layout")

    def section(prefix):
        return {key[len(prefix):]: value for key, value in meta.items() if key.startswith(prefix)}

    def save(name, value):
        path = directory / name
        path.write_text(json.dumps(value, ensure_ascii=False, separators=(",", ":")), encoding="utf8")
        return path

    text = section("drama3.text.")
    text.update(rope_parameters=dict(rope_theta=text["rope_theta"],
                partial_rotary_factor=text["rotary_dim"] / text["head_dim"]),
                layernorm_zero_centered_gamma=True, tie_word_embeddings=False)
    audio = section("drama3.audio_decoder.")
    audio.update(rotary_percent=audio["rotary_dim"] / audio["head_dim"], rotary_interleaved=True,
                 layernorm_zero_centered_gamma=True, attention_output_gate=True, decoder_type="codebook_mtp_shared")
    save("config.json", dict(model_type="fish_omni", speech_template_version="reference-bracket-v1",
                             text_config=text, audio_decoder_config=audio, eos_token_id=meta["drama3.eos_token_id"],
                             semantic_start_token_id=meta["drama3.semantic_start_token_id"],
                             semantic_end_token_id=meta["drama3.semantic_end_token_id"]))
    tokenizer = section("drama3.tokenizer.")
    tokens = tokenizer["tokens"]
    added = [dict(id=i, content=tokens[i], special=True, normalized=False, single_word=False,
                  lstrip=False, rstrip=False) for i in tokenizer["added_ids"]]
    save("tokenizer_config.json", dict(added_tokens_decoder={str(t["id"]):t for t in added},
                                      eos_token=tokens[meta["drama3.eos_token_id"]]))
    save("tokenizer.json", dict(added_tokens=added, model=dict(type="BPE",
         vocab={t:i for i,t in enumerate(tokens)}, merges=tokenizer["merges"])))
    spec = json.loads(source_spec.read_bytes())
    spec["sources"][0]["roots"]["model"] = directory.resolve().as_posix()
    return save("speech.json", spec)
