"""Rebuild the local models with python -m evals.train. Never reads evaluation cases."""

import json

import numpy as np
from sklearn.linear_model import LogisticRegression

from app.services.models import DATA, features, legal_vectors


def train():
    examples = json.loads((DATA / "triage.json").read_text(encoding="utf8"))
    labels, rows = zip(
        *[(key, features(text)) for key, texts in examples.items() for text in texts]
    )
    matrix = np.zeros((len(rows), 2048))
    for i, row in enumerate(rows):
        for j, value in row.items():
            matrix[i, j] = value
    model = LogisticRegression(C=20, max_iter=500, class_weight="balanced").fit(matrix, labels)
    # SVD of bilingual TF-IDF. Store the small fold-in map, not a pickled model.
    corpus = json.loads((DATA / "legal.json").read_text(encoding="utf8"))
    _, idf, vectors = legal_vectors(corpus)
    x = np.array([[d.get(t, 0) for t in sorted(idf)] for d in vectors])
    u, s, _ = np.linalg.svd(x, full_matrices=False)
    result = {
        "classes": list(model.classes_),
        "intercepts": model.intercept_.round(6).tolist(),
        "coefficients": np.rint(model.coef_ * 1000).astype(int).tolist(),
        "corpus": [r["id"] for r in corpus],
        "projection": (u[:, :10] / s[:10]).round(9).tolist(),
    }
    (DATA / "model.json").write_text(json.dumps(result, separators=(",", ":")) + "\n")


if __name__ == "__main__":
    train()
