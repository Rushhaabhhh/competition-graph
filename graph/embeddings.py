"""Optional local sentence-transformer embedding backend."""
def encode_profiles(companies, model_name):
    try:
        from sentence_transformers import SentenceTransformer
    except ImportError as exc:
        raise RuntimeError("Install sentence-transformers and provide the model weights to use --embedding-model.") from exc
    model = SentenceTransformer(model_name, local_files_only=True)
    ids = list(companies)
    documents = [
        "query: " + " ".join(sorted(companies[company_id].terms))
        for company_id in ids
    ]
    vectors = model.encode(documents, batch_size=32, normalize_embeddings=True, show_progress_bar=True)
    return {company_id: vector for company_id, vector in zip(ids, vectors)}
