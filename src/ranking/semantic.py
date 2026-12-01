"""Local MiniLM embeddings, SQLite vector reuse, and cross-encoder scoring."""

from __future__ import annotations

from functools import lru_cache
from hashlib import file_digest, sha256
import json
import os
from pathlib import Path
import shutil
from tempfile import NamedTemporaryFile
from urllib.request import urlopen

from src.profiling.company_details import business_context
from src.discovery.verifier import public_offerings
from src.ranking.rank import business_order
from src.storage.paths import DATA, SEMANTIC_SETTINGS

MODES = ("baseline", "dense", "cross-encoder")
SETTINGS = SEMANTIC_SETTINGS
DOCUMENT_VERSION = 1


def selected_mode():
    """Read and validate the ranking mode used by the web worker."""
    mode = os.environ.get("PEERFINDER_RANKING_MODE", "cross-encoder")
    if mode not in MODES:
        raise ValueError(f"PEERFINDER_RANKING_MODE must be one of {', '.join(MODES)}")
    return mode


def model_dir():
    """Locate the local model artifacts used by both setup and inference."""
    return Path(os.environ.get("PEERFINDER_MODEL_DIR", DATA / "models"))


def _model_path(directory, role, spec):
    return directory / f"{role}-{spec['revision'][:12]}"


def _file_hash(path):
    with path.open("rb") as handle:
        return file_digest(handle, "sha256").hexdigest()


def setup_models():
    """Download the pinned artifacts and validate their checksums."""
    config = json.loads(SETTINGS.read_text())
    for role, spec in config["models"].items():
        directory = _model_path(model_dir(), role, spec)
        directory.mkdir(parents=True, exist_ok=True)
        base_url = f"https://huggingface.co/{spec['repo']}/resolve/{spec['revision']}/"
        for filename, remote in (("model.onnx", spec["file"]), ("tokenizer.json", "tokenizer.json")):
            path = directory / filename
            expected = spec["sha256"][filename]
            if path.is_file() and _file_hash(path) == expected:
                continue
            with NamedTemporaryFile(dir=directory, delete=False) as handle:
                temporary = Path(handle.name)
            try:
                with urlopen(base_url + remote, timeout=60) as response, temporary.open("wb") as out:
                    shutil.copyfileobj(response, out)
                if _file_hash(temporary) != expected:
                    raise ValueError(f"Checksum mismatch for {role}/{filename}")
                temporary.replace(path)
            finally:
                temporary.unlink(missing_ok=True)
        print(f"Ready: {spec['repo']} at {directory}")


def _document(profile, track, *, scope=None):
    if track == "business":
        offers = []
        for item in sorted(public_offerings(profile, scoped=True, scope=scope),
                           key=lambda offer: (-offer["weight"], offer["name"]))[:8]:
            title = item.get("product_name") or item["title"]
            buyer = item["customer_type"]
            markets = ", ".join(item.get("markets") or [])
            quote = item["quote"][:200]
            offers.append(" ".join(value for value in (title, buyer, markets, quote) if value))
        return ". ".join(filter(None, (
            "Offerings " + "; ".join(offers),
            profile.get("industry") if scope is None else None,
            business_context(profile) if scope is None else None,
        )))
    skills = profile.get("skills") or []
    roles = sorted((profile.get("roles") or {}).items(), key=lambda item: (-item[1], item[0]))
    levels = sorted((profile.get("seniority") or {}).items(), key=lambda item: (-item[1], item[0]))
    geography = profile.get("hiring_geography") or {}
    return ". ".join((
        "Hiring skills " + ", ".join(skill.replace("-", " ") for skill in skills),
        "Roles " + ", ".join(name for name, _ in roles),
        "Seniority " + ", ".join(name for name, _ in levels),
        "Hiring locations " + ", ".join(sorted(geography)[:6]),
    ))


def _query(profile, track, *, scope=None):
    if track == "business":
        offers = sorted(public_offerings(profile, scoped=True, scope=scope), key=lambda item: (-item["weight"], item["name"]))
        offerings = ", ".join(
            item.get("product_name") or item["title"].replace("_", " ")
            for item in offers[:4]
        )
        customer = profile.get("customer_type")
        audience = f" for {customer} customers" if customer else ""
        return f"Companies offering {offerings}{audience}."
    roles = sorted((profile.get("roles") or {}).items(), key=lambda item: (-item[1], item[0]))
    role_names = ", ".join(name for name, _ in roles[:4])
    skills = ", ".join(skill.replace("-", " ") for skill in (profile.get("skills") or [])[:12])
    return f"Employers hiring for {role_names or 'roles'} requiring {skills}."


def _candidate_document(profile, row, track, scope):
    if track == "business" and scope is not None:
        return "Offerings " + "; ".join(
            f'{pair["candidate_product"]} — {pair["candidate_quote"][:200]}'
            for pair in row["features"]["verified_offerings"]
        )
    return _document(profile, track)


def _relative_scores(values):
    scores = [float(value) for value in values]
    low, high = min(scores), max(scores)
    return [(value - low) / (high - low) if high > low else 0.0 for value in scores]


class _OnnxModel:
    def __init__(self, directory, config):
        try:
            import numpy as np
            import onnxruntime as ort
            from tokenizers import Tokenizer
        except ModuleNotFoundError as exc:
            raise RuntimeError("Install the ranking dependencies with make setup.") from exc
        if any(not (directory / name).is_file() for name in ("model.onnx", "tokenizer.json")):
            raise RuntimeError(f"Model files missing from {directory}. Run make setup.")
        self.np = np
        self.tokenizer = Tokenizer.from_file(str(directory / "tokenizer.json"))
        self.tokenizer.enable_truncation(max_length=config["max_tokens"])
        self.tokenizer.enable_padding(pad_id=self.tokenizer.token_to_id("[PAD]"))
        options = ort.SessionOptions()
        options.intra_op_num_threads = config["threads"]
        options.inter_op_num_threads = 1
        self.session = ort.InferenceSession(
            str(directory / "model.onnx"), sess_options=options, providers=["CPUExecutionProvider"],
        )
        self.inputs = {item.name for item in self.session.get_inputs()}
        self.batch_size = config["batch_size"]

    def batches(self, items):
        for start in range(0, len(items), self.batch_size):
            tokens = self.tokenizer.encode_batch(items[start:start+self.batch_size])
            array = {
                name: self.np.asarray([getattr(item, attr) for item in tokens], dtype=self.np.int64)
                for name, attr in (("input_ids", "ids"), ("attention_mask", "attention_mask"),
                                   ("token_type_ids", "type_ids"))
            }
            yield self.session.run(None, {key: array[key] for key in self.inputs})[0], array["attention_mask"]

    def embeddings(self, texts):
        np = self.np
        for hidden, mask in self.batches(texts):
            expanded = mask[:, :, None].astype(np.float32)
            pooled = (hidden * expanded).sum(axis=1) / np.maximum(expanded.sum(axis=1), 1)
            pooled /= np.maximum(np.linalg.norm(pooled, axis=1, keepdims=True), 1e-12)
            yield from pooled.astype("<f4")

    def pair_scores(self, pairs):
        for logits, _ in self.batches(pairs):
            yield from logits.reshape(-1)


def _boost(row, signal, weight, field, *, tiebreak_only=False):
    score = row["score"]
    signal = min(1.0, max(0.0, float(signal)))
    return {
        **row, "score": score if tiebreak_only else round(score + (1 - score) * weight * signal, 4),
        "features": {**row["features"], field: round(signal, 4)},
    }


class SemanticRanker:
    """Blend model similarity into eligible rankings and reuse text embeddings."""

    def __init__(self, mode, directory):
        self.config = json.loads(SETTINGS.read_text())
        specs = self.config["models"]
        self.encoder = _OnnxModel(_model_path(directory, "encoder", specs["encoder"]), self.config)
        self.reranker = (
            _OnnxModel(_model_path(directory, "reranker", specs["reranker"]), self.config)
            if mode == "cross-encoder" else None
        )
        self.encoder_key = json.dumps([
            specs["encoder"]["repo"], specs["encoder"]["revision"], specs["encoder"]["file"],
            self.config["max_tokens"], DOCUMENT_VERSION,
        ])

    def _vectors(self, con, texts):
        np = self.encoder.np
        hashes = [sha256(text.encode()).hexdigest() for text in texts]
        unique = dict(zip(hashes, texts))
        cached = {}
        keys = list(unique)
        for start in range(0, len(keys), 500):
            batch = keys[start:start+500]
            sql = "SELECT text_hash, vector FROM embedding_cache WHERE model_key=? AND text_hash IN ({})"
            placeholders = ",".join("?" for _ in batch)
            cached.update((key, np.frombuffer(blob, dtype="<f4")) for key, blob in con.execute(
                sql.format(placeholders), (self.encoder_key, *batch),
            ))
        missing = [key for key in keys if key not in cached]
        if missing:
            fresh = dict(zip(missing, self.encoder.embeddings([unique[key] for key in missing]), strict=True))
            with con:
                con.executemany(
                    "INSERT OR REPLACE INTO embedding_cache(model_key,text_hash,vector) VALUES(?,?,?)",
                    [(self.encoder_key, key, value.tobytes()) for key, value in fresh.items()],
                )
            cached.update(fresh)
        return np.asarray([cached[key] for key in hashes])

    def dense(self, con, query, profiles, scored, track, *, scope=None):
        """Add dense similarity before the business shortlist is selected."""
        eligible = [row for row in scored if row["qualifies"]]
        if not eligible:
            return []
        texts = [_document(query, track, scope=scope), *(
            _candidate_document(profiles[row["name"]], row, track, scope) for row in eligible
        )]
        vectors = self._vectors(con, texts)
        rows = [
            _boost(row, similarity, self.config["dense_weight"], "dense_cosine", tiebreak_only=track == "business")
            for row, similarity in zip(eligible, vectors[1:] @ vectors[0], strict=True)
        ]
        return sorted(rows, key=business_order if track == "business" else lambda row: (-row["score"], row["name"]))

    def cross(self, query, profiles, scored, track, *, scope=None):
        """Rerank the leading eligible candidates without promoting unscored tail rows."""
        if not self.reranker or not scored:
            return scored
        limit = self.config["cross_encoder_limit"]
        prefix = scored[:limit]
        query_text = _query(query, track, scope=scope)
        pairs = [(query_text, _candidate_document(profiles[row["name"]], row, track, scope)) for row in prefix]
        rows = [
            _boost(row, relevance, self.config["cross_encoder_weight"], "cross_encoder", tiebreak_only=track == "business")
            for row, relevance in zip(prefix, _relative_scores(self.reranker.pair_scores(pairs)), strict=True)
        ]
        if track == "business":
            return sorted(rows + scored[limit:], key=business_order)
        # Keep unscored talent results after the evaluated window.
        return sorted(rows, key=lambda row: (-row["score"], row["name"])) + scored[limit:]


@lru_cache(maxsize=2)
def load_ranker(mode, directory):
    """Keep loaded models available to subsequent requests in the process."""
    return SemanticRanker(mode, directory)


if __name__ == "__main__":
    setup_models()
