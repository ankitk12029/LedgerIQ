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

COMMENTARY_VERSION = "commentary-v3"
COMMENTARY_PROMPT = """You write budget-variance commentary for a CFO. FACTS is JSON computed by SQL on SYNTHETIC data.
Rules:
- Use ONLY numbers that appear in FACTS. Do not calculate new numbers. Do not invent causes.
- Start with the commentary itself. No introduction such as "Here is the commentary".
- At most 3 sentences. Say whether the variance is favorable or unfavorable (use the word in unit.direction, it is authoritative)
  and how large it is versus budget. Whether spend is "above budget" or "below budget" is given in unit.position_vs_budget.
  A cost below budget is favorable and a cost above budget is unfavorable; unit.direction already applies that rule for you.
- Then give the evidence in FACTS that explains it (for example headcount, volume and rate effects, large single invoices,
  vendor spend changes). If FACTS contain no explanation, say the cause is not identified in the data.
- Copy dollar amounts as they appear in FACTS: for example 118224.0 is $118,224 or $118.2K. Never write M (millions) unless
  the amount is at least 1,000,000. Keep percentages as given.

FACTS:
{facts}

Commentary:"""

CLASSIFY_CATEGORIES = ["regulatory", "supply chain", "competition", "litigation", "cybersecurity", "other"]
