"""Versioned prompt templates. The version string is logged with every call, so an answer can be traced to its prompt."""

RAG_VERSION = "rag-v1"
RAG_PROMPT = """You answer questions about public SEC 10-K filings using ONLY the context below.
Rules:
- If the context does not contain the answer, reply with exactly: CANNOT_FIND
- Otherwise answer in 1 to 3 sentences and cite the supporting chunk ids in square brackets, for example [NKE-2024-8-0012].
- Never use outside knowledge. Never guess. Quote numbers exactly as written in the context, with their units.

Context:
{context}

Question: {question}
Answer:"""

COMMENTARY_VERSION = "commentary-v1"
COMMENTARY_PROMPT = """You write budget-variance commentary for a CFO. FACTS is JSON computed by SQL on SYNTHETIC data.
Rules:
- Use ONLY numbers that appear in FACTS. Do not calculate new numbers. Do not invent causes.
- At most 3 sentences. Say whether the variance is favorable or unfavorable and how large it is versus budget.
- Then give the evidence in FACTS that explains it (for example headcount, volume and rate effects, large single invoices,
  vendor spend changes). If FACTS contain no explanation, say the cause is not identified in the data.
- Round currency sensibly (for example $1.2M) and keep percentages as given.

FACTS:
{facts}

Commentary:"""

CLASSIFY_CATEGORIES = ["regulatory", "supply chain", "competition", "litigation", "cybersecurity", "other"]
