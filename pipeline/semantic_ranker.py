from __future__ import annotations

from typing import Any


def load_semantic_model(model_name: str):
	"""Load a SentenceTransformer model (lazy import, optional dependency)."""
	from sentence_transformers import SentenceTransformer

	return SentenceTransformer(model_name)


def _job_text(match: dict[str, Any]) -> str:
	return " | ".join(
		[
			str(match.get("job_title", "")),
			str(match.get("job_function", "")),
			str(match.get("experience_required", "")),
			str(match.get("qualification", "")),
		]
	).strip()


def rerank_job_matches(
	model,
	resume_text: str,
	job_matches: list[dict[str, Any]],
	semantic_weight: float = 0.35,
) -> list[dict[str, Any]]:
	"""
	Blend rule score with semantic similarity and re-rank.

	`final_score` is preserved; `semantic_score` and `hybrid_score` are added.
	"""
	if not model or not resume_text.strip() or not job_matches:
		return job_matches

	job_texts = [_job_text(match) for match in job_matches]
	embeddings = model.encode(
		[resume_text] + job_texts,
		normalize_embeddings=True,
		convert_to_numpy=True,
	)

	resume_embedding = embeddings[0]
	job_embeddings = embeddings[1:]

	for index, match in enumerate(job_matches):
		similarity = float(resume_embedding @ job_embeddings[index])
		semantic_score = round(((similarity + 1.0) / 2.0) * 100.0, 2)
		rule_score = float(match.get("final_score", 0.0))
		hybrid_score = round(
			((1.0 - semantic_weight) * rule_score) + (semantic_weight * semantic_score),
			2,
		)
		match["semantic_score"] = semantic_score
		match["hybrid_score"] = hybrid_score

	job_matches.sort(
		key=lambda item: (
			len(item.get("matched_skills", [])),
			item.get("skill_score", 0.0),
			item.get("hybrid_score", item.get("final_score", 0.0)),
			item.get("final_score", 0.0),
		),
		reverse=True,
	)

	for rank, match in enumerate(job_matches, start=1):
		match["rank"] = rank

	return job_matches
