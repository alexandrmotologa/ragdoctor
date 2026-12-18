# Evaluation Math and Detection Rules

## 1. Hybrid Deterministic Retrieval

`ragdoctor` scores every chunk $c \in C$ against query $q$ without external embedding APIs by combining lexical BM25 with character n-gram TF-IDF cosine similarity:

$$\text{Score}(q, c) = 0.6 \cdot \text{BM25}_{\text{norm}}(q, c) + 0.4 \cdot \text{Cosine}_{\text{ngram}}(q, c)$$

### BM25 Scoring and Normalization

With standard parameters $k_1 = 1.5$ and $b = 0.75$:

$$\text{BM25}(q, c) = \sum_{t \in q} \text{IDF}(t) \cdot \frac{f(t, c) \cdot (k_1 + 1)}{f(t, c) + k_1 \cdot \left(1 - b + b \cdot \frac{|c|}{\text{avgdl}}\right)}$$

Per query, raw BM25 scores are min-max normalized against the top candidate maximum (clamped to $[0, 1]$ when `max_bm25 > 0`) so lexical and cosine signals combine on a bounded $[0, 1]$ scale.

### Character N-Gram TF-IDF Cosine

Tokens and character 3-grams and 4-grams capture morphological variants, hyphenated product SKUs, and partial troubleshooting terms when exact word forms differ.

## 2. Chunk Utilization and Coverage Gaps

Given production query log $Q$ and retrieval cutoff $K$ (default $K = 5$):

- **Hit Count**: $\text{topKHits}(c)$ counts how many queries in $Q$ retrieve chunk $c$ in their top $K$ results with $\text{Score}(q, c) > 0.05$.
- **Dead-Chunk Ratio**:

$$\text{DeadChunkRatio} = \begin{cases} 0.0 & \text{if } |C| = 0 \\ \frac{|\{c \in C : \text{topKHits}(c) = 0\}|}{|C|} \cdot 100 & \text{otherwise} \end{cases}$$

- **Coverage Gap**: A query $q \in Q$ enters `COVERAGE_GAPS` when $\max_{c \in C} \text{Score}(q, c) < \tau$ (default $\tau = 0.38$).

## 3. A/B Chunking Metrics

Over labeled queries $Q_L \subseteq Q$ that specify an expected document or answer span:

- **Recall@K**: Fraction of labeled queries where at least one chunk from the expected document or containing the expected answer tokens appears in the top $K$ results ($K \in \{3, 5\}$).
- **Mean Reciprocal Rank (MRR)**:

$$\text{MRR} = \frac{1}{|Q_L|} \sum_{q \in Q_L} \frac{1}{\text{rank}_q}$$

where $\text{rank}_q$ is the 1-based position of the first matching chunk in the top $K$ (or $0$ contribution if absent).

## 4. Cross-Document Contradiction Rules

Sentences and list clauses are extracted with line numbers and normalized metadata (effective year from filename or frontmatter):

1. **`NUMERIC_CONFLICT`**: Two clauses from distinct documents (`docA != docB`) share at least 2 domain content tokens and contain compatible numeric units (`days`, `hours`, `minutes`, `percent`, `eur`, `usd`, `gb`, `mb`, `users`) with different values.
2. **`POLARITY_CONFLICT`**: Two clauses from distinct documents share at least 2 domain content tokens where one asserts affirmative obligation/permission (`must`, `required`, `allowed`, `permitted`, `included`, `enabled`) and the other asserts prohibition/negation (`never`, `prohibited`, `not allowed`, `excluded`, `disabled`, `deprecated`).
3. **`STALE_DATE_SUPERSESSION`**: A clause pair conflicts across documents whose inferred policy years differ (for example `2024` vs `2026`), identifying the older document as superseded.

## 5. Composite RAG Health Score (0 to 100)

Starting from `100.0`:
- Subtract contradiction penalty: up to `40` points weighted by severity (`HIGH`: `10`, `MEDIUM`: `6`, `LOW`: `3`).
- Subtract dead-chunk penalty: `0.35 * DeadChunkRatio` (up to `30` points).
- Subtract coverage-gap penalty: `0.40 * CoverageGapRatio` (up to `30` points).

The result is clamped to `[0, 100]`.
