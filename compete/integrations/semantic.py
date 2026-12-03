"""Optional dense semantics: sentence embeddings and a cross-encoder reranker (ONNX).

Lexical matching misses paraphrases ("storefront" vs "online store", "deliver digital
content" vs "website content management"). When onnxruntime, tokenizers and numpy are
installed and the pinned models are downloaded (`compete models`), this module adds:

  * offering embeddings (all-MiniLM-L6-v2) used as a retrieval channel and as a second
    similarity for product-line matching, and
  * a cross-encoder (ms-marco-MiniLM-L6-v2) that rescores the top candidate per line.

Without the packages everything still runs lexically. Model files are verified against
the SHA-256 values in data/reference/semantic_ranking.json before use.
"""

import hashlib
import json
import urllib.request
from pathlib import Path

from ..config import MODELS as MODEL_DIR, REFERENCE

SPEC = REFERENCE / "semantic_ranking.json"
MODELS = MODEL_DIR

try:  # optional dependencies
    import numpy as np
    import onnxruntime as ort
    from tokenizers import Tokenizer
except ImportError:  # pragma: no cover - depends on the environment
    np = ort = Tokenizer = None


def spec():
    if SPEC.exists():
        return json.loads(SPEC.read_text(encoding="utf-8"))
    return None


def _sha(path):
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def download(log=print):
    """Fetch the pinned model revisions and verify every file's SHA-256."""
    config = spec()
    if not config:
        raise FileNotFoundError(f"No model specification at {SPEC}")
    for role, model in config["models"].items():
        folder = MODELS / role
        folder.mkdir(parents=True, exist_ok=True)
        files = {"model.onnx": model["file"], "tokenizer.json": "tokenizer.json"}
        for local, remote in files.items():
            target = folder / local
            expected = model["sha256"][local]
            if target.exists() and _sha(target) == expected:
                continue
            url = f"https://huggingface.co/{model['repo']}/resolve/{model['revision']}/{remote}"
            log(f"downloading {model['repo']}/{remote}")
            urllib.request.urlretrieve(url, target)
            actual = _sha(target)
            if actual != expected:
                target.unlink()
                raise ValueError(f"SHA-256 mismatch for {model['repo']}/{remote}: {actual}")
    return True


class Semantic:
    """Lazy holder for the encoder and reranker sessions."""

    def __init__(self):
        config = spec() or {}
        self.batch = config.get("batch_size", 32)
        self.max_tokens = config.get("max_tokens", 192)
        self.threads = config.get("threads", 4)
        self.limit = config.get("cross_encoder_limit", 50)
        self._encoder = self._reranker = None
        self.available = bool(np is not None and config and all(
            (MODELS / role / name).exists() for role in ("encoder", "reranker") for name in ("model.onnx", "tokenizer.json")
        ))

    def _session(self, role):
        options = ort.SessionOptions()
        options.intra_op_num_threads = self.threads
        session = ort.InferenceSession(str(MODELS / role / "model.onnx"), options, providers=["CPUExecutionProvider"])
        tokenizer = Tokenizer.from_file(str(MODELS / role / "tokenizer.json"))
        tokenizer.enable_truncation(self.max_tokens)
        tokenizer.enable_padding()
        return session, tokenizer

    def _feed(self, session, encodings):
        ids = np.array([e.ids for e in encodings], dtype=np.int64)
        mask = np.array([e.attention_mask for e in encodings], dtype=np.int64)
        feed = {"input_ids": ids, "attention_mask": mask}
        if any(i.name == "token_type_ids" for i in session.get_inputs()):
            feed["token_type_ids"] = np.array([e.type_ids for e in encodings], dtype=np.int64)
        return feed, mask

    def encode(self, texts):
        """L2-normalized mean-pooled sentence embeddings, shape (n, 384), float32."""
        if self._encoder is None:
            self._encoder = self._session("encoder")
        session, tokenizer = self._encoder
        output = []
        for start in range(0, len(texts), self.batch):
            encodings = tokenizer.encode_batch([t or " " for t in texts[start : start + self.batch]])
            feed, mask = self._feed(session, encodings)
            hidden = session.run(None, feed)[0]
            weights = mask[..., None].astype(np.float32)
            pooled = (hidden * weights).sum(axis=1) / np.clip(weights.sum(axis=1), 1e-9, None)
            pooled /= np.clip(np.linalg.norm(pooled, axis=1, keepdims=True), 1e-9, None)
            output.append(pooled.astype(np.float32))
        return np.vstack(output) if output else np.zeros((0, 384), dtype=np.float32)

    def rerank(self, query, passages):
        """Cross-encoder relevance of each passage to the query, squashed to 0..1."""
        if not passages:
            return []
        if self._reranker is None:
            self._reranker = self._session("reranker")
        session, tokenizer = self._reranker
        scores = []
        for start in range(0, len(passages), self.batch):
            chunk = passages[start : start + self.batch]
            encodings = tokenizer.encode_batch([(query, p or " ") for p in chunk])
            feed, _ = self._feed(session, encodings)
            logits = session.run(None, feed)[0].reshape(-1)
            scores.extend((1.0 / (1.0 + np.exp(-logits))).tolist())
        return scores


def pack(vector):
    return np.asarray(vector, dtype=np.float16).tobytes()


def unpack(blob):
    return np.frombuffer(blob, dtype=np.float16).astype(np.float32)


# ---------------------------------------------------------------- stored embeddings
def offering_text(company_name, offering):
    """Offering text for embedding with the company's own name removed: brand words would
    otherwise make every product of one company look alike."""
    import re

    words = [w for w in re.findall(r"[A-Za-z0-9]+", company_name or "") if len(w) > 1]
    pattern = re.compile(r"\b(?:" + "|".join(map(re.escape, words)) + r")\b", re.IGNORECASE) if words else None
    parts = [offering.get("name"), offering.get("description"), offering.get("quote")]
    seen, kept = set(), []
    for part in parts:
        part = (pattern.sub(" ", part) if pattern and part else part or "").strip(" :;,-")
        part = " ".join(part.split())
        key = part.lower()
        if len(key) > 2 and key not in seen:
            seen.add(key)
            kept.append(part)
    if not kept:
        return offering.get("name") or company_name
    return kept[0] + (": " + "; ".join(kept[1:]) if len(kept) > 1 else "")


def embed_store(store, model, ids=None, log=None):
    """Embed offerings whose text changed since the last run (incremental, batched)."""
    if ids is None:
        ids = store.all_company_ids()
    pending = []
    for start in range(0, len(ids), 1000):
        chunk = ids[start : start + 1000]
        companies = store.companies(chunk)
        offers = store.offerings_for(chunk)
        known = {}
        marks = ",".join("?" * len(chunk))
        for company_id, item, digest in store.db.execute(f"SELECT company_id, item, text_hash FROM embedding WHERE company_id IN ({marks})", chunk):
            known[(company_id, item)] = digest
        for company_id in chunk:
            for offering in offers.get(company_id, []):
                body = offering_text(companies[company_id]["name"], offering)
                digest = hashlib.sha1(body.encode("utf-8")).hexdigest()[:16]
                if known.get((company_id, offering["id"])) != digest:
                    pending.append((company_id, offering["id"], body, digest))
    for start in range(0, len(pending), 256):
        batch = pending[start : start + 256]
        vectors = model.encode([body for _, _, body, _ in batch])
        store.db.executemany(
            "INSERT OR REPLACE INTO embedding VALUES (?,?,?,?)",
            [(c, i, pack(v), d) for (c, i, _, d), v in zip(batch, vectors)],
        )
        store.commit()
        if log:
            log(f"embedded {min(start + 256, len(pending))}/{len(pending)}")
    return len(pending)


class DenseIndex:
    """In-memory matrix of offering embeddings for brute-force cosine search.

    Fine for millions of offerings on one machine; beyond that swap in an ANN index
    (FAISS/HNSW, or OpenSearch k-NN) behind the same `search` method."""

    def __init__(self, store):
        rows = store.db.execute("SELECT company_id, item, vec FROM embedding").fetchall()
        self.keys = [(r[0], r[1]) for r in rows]
        self.matrix = np.vstack([unpack(r[2]) for r in rows]) if rows else np.zeros((0, 384), dtype=np.float32)
        self.by_key = {key: i for i, key in enumerate(self.keys)}

    def vector(self, company_id, item):
        index = self.by_key.get((company_id, item))
        return None if index is None else self.matrix[index]

    def search(self, query, limit):
        if not len(self.keys):
            return []
        scores = self.matrix @ query
        top = np.argpartition(-scores, min(limit, len(scores) - 1))[:limit]
        return sorted(((float(scores[i]), self.keys[i]) for i in top), reverse=True)
