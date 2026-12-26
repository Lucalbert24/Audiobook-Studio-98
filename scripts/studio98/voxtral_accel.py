"""Safe, non-invasive MLX acceleration wrapper for Voxtral-4B-TTS.

Applies only mathematically equivalent / dual-ASR-verified optimizations without
modifying installed `mlx_audio` site-packages:
  1. Hoists `llm_projection` outside the 7-step Euler acoustic loop and precomputes
     the 7 fixed sinusoidal `time_projection` embeddings once per model load.
  2. Uses fused GQA `mx.fast.scaled_dot_product_attention` in the acoustic transformer.
  3. Compiles the fixed-shape 7-step Euler loop with `mx.compile` (passing RNG noise
     explicitly to preserve deterministic chunk seeds).
  4. Caches the ~171-token voice conditioning KV-cache prefix once per voice (~17.4 MiB).
  5. Caches `WeightNormConv` normalized weights + `SemanticCodebook` and uses SDPA in
     the audio tokenizer decoder (saving ~64 MiB peak MLX memory on long chunks).
  6. Precomputes codebook global offsets and removes per-step dummy allocations and
     mid-loop `i % 50` cache flushes.
"""
from __future__ import annotations

import math
import time
import mlx.core as mx


class VoxtralAccelerator:
    """Wraps a loaded mlx_audio Voxtral Model for accelerated, lower-peak inference."""

    def __init__(self, model):
        self.model = model
        self._global_offsets: mx.array | None = None
        self._precomputed_time_embs: list[mx.array] = []
        self._compiled_euler = None
        self._voice_prefix_cache: dict[str, tuple[tuple[int, ...], list[tuple[mx.array, mx.array]]]] = {}
        self._cached_conv_weights: dict[int, mx.array] = {}
        self._cached_semantic_cb: mx.array | None = None
        self._cached_alibi_masks: dict[tuple[int, int], mx.array] = {}
        self.stats = {
            "acceleratorEnabled": True,
            "acceleratorStatus": "initializing",
            "optimizationsApplied": [],
            "eulerCompiled": False,
            "fallbackUsed": False,
            "prefixCacheHits": 0,
            "prefixCacheMisses": 0,
            "prefill_s": 0.0,
            "transformer_decode_s": 0.0,
            "audio_decoder_s": 0.0,
            "sync_s": 0.0,
        }
        self._prepare()

    def _prepare(self) -> None:
        cfg = self.model.config
        n_special = 2
        semantic_size = cfg.semantic_codebook_size + n_special
        acoustic_size = cfg.acoustic_codebook_size + n_special
        offsets = [0] + [semantic_size + i * acoustic_size for i in range(cfg.n_acoustic_codebook)]
        self._global_offsets = mx.array(offsets, dtype=mx.int32).reshape(1, len(offsets))

        at = self.model.acoustic_transformer
        args = at.args
        n_steps = args.n_denoising_steps
        dtype = at.norm.weight.dtype
        self._precomputed_time_embs = [
            at.time_projection(at._time_embedding(mx.full((2,), step / (n_steps - 1))).astype(dtype))
            for step in range(n_steps - 1)
        ]

        tok = self.model.audio_tokenizer
        self._cached_semantic_cb = tok.quantizer.semantic_codebook.codebook
        for i in range(0, len(tok.decoder_blocks), 2):
            conv = tok.decoder_blocks[i].conv
            stride = tok._strides[i // 2]
            w = conv._get_weight()
            self._cached_conv_weights[id(conv)] = w.transpose(1, 2, 0) if stride > 1 else w.transpose(0, 2, 1)
        out_conv = tok.output_proj.conv
        self._cached_conv_weights[id(out_conv)] = out_conv._get_weight().transpose(0, 2, 1)

        mx.eval(
            self._global_offsets,
            self._cached_semantic_cb,
            *self._precomputed_time_embs,
            *self._cached_conv_weights.values(),
        )
        self._build_compiled_euler()
        self.stats["eulerCompiled"] = self._compiled_euler is not None
        self.stats["optimizationsApplied"] = [
            "acoustic_llm_proj_hoist",
            "acoustic_precomputed_time_emb",
            "acoustic_gqa_sdpa",
            "acoustic_euler_mx_compile",
            "voice_prefix_kv_cache",
            "decoder_cached_weights_sdpa",
            "precomputed_codebook_offsets",
            "no_mid_loop_clear_cache",
        ]
        self.stats["acceleratorStatus"] = "active"

    def _acoustic_attention(self, attn, x: mx.array) -> mx.array:
        B, T, _ = x.shape
        q = attn.wq(x).reshape(B, T, attn.n_heads, attn.head_dim).transpose(0, 2, 1, 3)
        k = attn.wk(x).reshape(B, T, attn.n_kv_heads, attn.head_dim).transpose(0, 2, 1, 3)
        v = attn.wv(x).reshape(B, T, attn.n_kv_heads, attn.head_dim).transpose(0, 2, 1, 3)
        out = mx.fast.scaled_dot_product_attention(q, k, v, scale=attn.scale)
        return attn.wo(out.transpose(0, 2, 1, 3).reshape(B, T, -1))

    def _build_compiled_euler(self) -> None:
        at = self.model.acoustic_transformer
        args = at.args
        n_steps = args.n_denoising_steps
        dt = 1.0 / (n_steps - 1)
        cfg_alpha = args.cfg_alpha
        ac_scale = (args.acoustic_codebook_size - 1) / 2.0
        ac_max = args.acoustic_codebook_size - 1
        sem_mask_start = args.semantic_codebook_size + 2
        time_embs = self._precomputed_time_embs
        accel = self

        def _decode_frame(llm_output: mx.array, noise: mx.array) -> mx.array:
            logits = at.semantic_codebook_output(llm_output).astype(mx.float32)
            logits = logits.at[:, sem_mask_start:].add(-1e9)
            logits = logits.at[:, 0].add(-1e9)
            semantic_codes = mx.argmax(logits, axis=-1)

            llm_batch = mx.concatenate([llm_output, mx.zeros_like(llm_output)], axis=0)
            llm_emb = at.llm_projection(llm_batch)

            x_t = (noise * args.sigma_max).astype(llm_output.dtype)
            for step in range(n_steps - 1):
                acoustic_emb = at.input_projection(mx.concatenate([x_t, x_t], axis=0))
                x = mx.stack([acoustic_emb, time_embs[step], llm_emb], axis=1)
                for layer in at.layers:
                    x = x + accel._acoustic_attention(layer.attention, layer.attention_norm(x))
                    x = x + layer.feed_forward(layer.ffn_norm(x))
                v_both = at.acoustic_codebook_output(at.norm(x)[:, 0, :])
                v = cfg_alpha * v_both[:1] + (1.0 - cfg_alpha) * v_both[1:]
                x_t = x_t + v * dt

            x_t = mx.clip(x_t, -1.0, 1.0)
            acoustic_codes = mx.clip(mx.round((x_t + 1.0) * ac_scale), 0, ac_max).astype(mx.int32) + 2
            return mx.concatenate([semantic_codes[:, None], acoustic_codes], axis=-1)

        self._compiled_euler = mx.compile(_decode_frame)

    def _get_alibi_mask(self, T: int, window_size: int, alibi_slopes: mx.array, dtype) -> mx.array:
        key = (T, window_size)
        cached = self._cached_alibi_masks.get(key)
        if cached is not None and cached.dtype == dtype:
            return cached
        positions = mx.arange(T)
        dist = positions[None, :] - positions[:, None]
        alibi = alibi_slopes[:, None, None] * dist[None, :, :].astype(mx.float32)
        causal_mask = mx.triu(mx.full((T, T), -1e9, dtype=mx.float32), k=1)
        if window_size > 0:
            causal_mask = causal_mask + mx.where(dist < -window_size, -1e9, 0.0).astype(mx.float32)
        mask = (alibi + causal_mask[None, :, :])[None, :, :, :].astype(dtype)
        if len(self._cached_alibi_masks) > 8:
            self._cached_alibi_masks.clear()
        self._cached_alibi_masks[key] = mask
        return mask

    def _decode_audio(self, codes: mx.array) -> mx.array:
        tok = self.model.audio_tokenizer
        semantic_emb = self._cached_semantic_cb[codes[:, :, 0] - 2]
        acoustic_emb = tok.quantizer.acoustic_codebook.decode(codes[:, :, 1:] - 2)
        x = mx.concatenate([semantic_emb, acoustic_emb], axis=-1)

        window_sizes = [2, 4, 8, 16]
        for i in range(0, len(tok.decoder_blocks), 2):
            conv = tok.decoder_blocks[i].conv
            xformer = tok.decoder_blocks[i + 1]
            stage_idx = i // 2
            stride = tok._strides[stage_idx]
            w = self._cached_conv_weights[id(conv)]
            if stride > 1:
                T_in = x.shape[1]
                x = mx.conv_transpose1d(x, w, stride=stride, padding=0)[:, : T_in * stride, :]
            else:
                k_sz = w.shape[1]
                pad_tot = k_sz - stride
                n_frames = (x.shape[1] - k_sz + pad_tot) / stride + 1
                target_len = (math.ceil(n_frames) - 1) * stride + (k_sz - pad_tot)
                x = mx.conv1d(conv._pad_1d(x, pad_tot, target_len - x.shape[1]), w, stride=stride)

            window = window_sizes[stage_idx] if stage_idx < len(window_sizes) else 16
            mask = self._get_alibi_mask(x.shape[1], window, tok._alibi_slopes, x.dtype)
            for layer in xformer.layers:
                attn = layer.attention
                h_in = layer.attention_norm(x)
                B, T, _ = h_in.shape
                q, k, v = attn.wq(h_in), attn.wk(h_in), attn.wv(h_in)
                if attn.q_norm is not None:
                    q, k = attn.q_norm(q), attn.k_norm(k)
                q = q.reshape(B, T, attn.n_heads, attn.head_dim).transpose(0, 2, 1, 3)
                k = k.reshape(B, T, attn.n_kv_heads, attn.head_dim).transpose(0, 2, 1, 3)
                v = v.reshape(B, T, attn.n_kv_heads, attn.head_dim).transpose(0, 2, 1, 3)
                out = mx.fast.scaled_dot_product_attention(q, k, v, scale=attn.scale, mask=mask)
                out = attn.wo(out.transpose(0, 2, 1, 3).reshape(B, T, -1))
                if layer.use_layer_scale:
                    out = out * layer.attention_scale
                x = x + out
                ff = layer.feed_forward(layer.ffn_norm(x))
                if layer.use_layer_scale:
                    ff = ff * layer.ffn_scale
                x = x + ff

        out_conv = tok.output_proj.conv
        w_out = self._cached_conv_weights[id(out_conv)]
        x = mx.conv1d(out_conv._pad_1d(x, w_out.shape[1] - 1, 0), w_out, stride=1)
        return x.reshape(x.shape[0], -1)

    def generate_waveform(self, *, text: str, voice: str, max_tokens: int = 2048) -> tuple[mx.array, int]:
        from mlx_audio.lm.models.cache import make_prompt_cache

        input_ids = self.model._encode_text(text, voice)
        lm_backbone = self.model.language_model.model.model

        use_prefix = False
        prefix_len = 0
        if self.model.config.audio_token_id in input_ids:
            last_audio = len(input_ids) - 1 - input_ids[::-1].index(self.model.config.audio_token_id)
            prefix_len = last_audio + 1
            if (
                prefix_len < len(input_ids)
                and self.model._text_to_audio_token_id is not None
                and input_ids[prefix_len] == self.model._text_to_audio_token_id
            ):
                prefix_len += 1
            if prefix_len < len(input_ids) and self.model.config.audio_token_id not in input_ids[prefix_len:]:
                use_prefix = True

        t_prefill = time.monotonic()
        cache = make_prompt_cache(self.model.language_model.model)
        if use_prefix:
            prefix_tuple = tuple(input_ids[:prefix_len])
            cached = self._voice_prefix_cache.get(voice)
            if cached is None or cached[0] != prefix_tuple:
                self.stats["prefixCacheMisses"] += 1
                p_ids = mx.array(input_ids[:prefix_len])[None, :]
                p_emb = self.model._build_input_embeddings(p_ids, voice)
                p_cache = make_prompt_cache(self.model.language_model.model)
                _ = lm_backbone(p_ids, cache=p_cache, input_embeddings=p_emb)
                kv_pairs = [(c.keys[..., :prefix_len, :], c.values[..., :prefix_len, :]) for c in p_cache]
                mx.eval(*[t for pair in kv_pairs for t in pair])
                # Keep at most 2 voices cached to bound memory on 8 GB hosts
                if len(self._voice_prefix_cache) >= 2:
                    self._voice_prefix_cache.clear()
                self._voice_prefix_cache[voice] = (prefix_tuple, kv_pairs)
                cached = self._voice_prefix_cache[voice]
            else:
                self.stats["prefixCacheHits"] += 1
            for c, (pk, pv) in zip(cache, cached[1]):
                c.update_and_fetch(pk, pv)
            s_ids = mx.array(input_ids[prefix_len:])[None, :]
            s_emb = self.model.language_model.embed_tokens(s_ids)
            hidden = lm_backbone(s_ids, cache=cache, input_embeddings=s_emb)
        else:
            self.stats["fallbackUsed"] = True
            all_ids = mx.array(input_ids)[None, :]
            all_emb = self.model._build_input_embeddings(all_ids, voice)
            hidden = lm_backbone(all_ids, cache=cache, input_embeddings=all_emb)
        self.stats["prefill_s"] += time.monotonic() - t_prefill

        t_loop = time.monotonic()
        at_n_ac = self.model.acoustic_transformer.args.n_acoustic_codebook
        all_codes = []
        for _ in range(max_tokens):
            h = hidden[:, -1, :]
            noise = mx.random.normal((h.shape[0], at_n_ac))
            codes = self._compiled_euler(h, noise)
            if codes[0, 0].item() <= 1:
                break
            all_codes.append(codes[:, None, :])
            global_codes = codes + self._global_offsets
            next_emb = self.model.audio_codebook_embeddings["embeddings"](global_codes).sum(axis=1, keepdims=True)
            hidden = lm_backbone(None, cache=cache, input_embeddings=next_emb)
        self.stats["transformer_decode_s"] += time.monotonic() - t_loop

        if not all_codes:
            raise RuntimeError("No audio frames generated")

        t_dec = time.monotonic()
        audio_codes = mx.concatenate(all_codes, axis=1)
        waveform = self._decode_audio(audio_codes).squeeze(0)
        mx.eval(waveform)
        self.stats["audio_decoder_s"] += time.monotonic() - t_dec
        token_count = len(all_codes)
        del audio_codes, all_codes, hidden, cache
        return waveform, token_count
