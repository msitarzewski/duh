# Epistemic Confidence

duh's confidence score combines three things: how far the challenging models back the answer (**panel agreement**), the theoretical limits of the question domain (**domain cap**), and whether the challengers actually tested the answer (**rigor**).

## Key concepts

### Panel agreement

Each challenger is told to find problems with the answer, so the critique alone says little about whether the answer holds up. After its critique, each challenger therefore sets its assigned role aside and ends with an honest overall verdict on the answer it reviewed:

| Verdict | Meaning | Score |
|---------|---------|-------|
| `VERDICT: sound` | The core answer is correct; only refinements needed | 1.0 |
| `VERDICT: minor` | Some errors or gaps, but the core conclusion holds | 0.8 |
| `VERDICT: major` | Significant errors; the core conclusion is doubtful | 0.5 |
| `VERDICT: wrong` | The core conclusion is wrong | 0.2 |

Panel agreement is the average score of the challengers' verdicts. Challenges flagged as sycophantic are left out, and so are challengers that gave no verdict. The verdict line stays in the challenge text, so the reviser and the reader see it; the CLI also shows it next to the challenger's name.

The verdicts rate the answer the challengers reviewed: in a one-round run, that is the first proposal. The final revision addresses their challenges, so a low agreement score means the models disagreed about the answer, not that the revision ignored them.

### Rigor

Rigor checks whether the challengers actually tested the answer. It ranges from 0.5 to 1.0: the share of challenges that were genuine rather than sycophantic (see [sycophancy detection](how-consensus-works.md#2-challenge)), scaled so that all-genuine challenges give 1.0 and all-sycophantic ones give 0.5.

### Domain caps

Not all questions can be answered with equal certainty. duh classifies each question's **intent** (via taxonomy) and applies a ceiling:

| Domain | Cap | Rationale |
|--------|-----|-----------|
| Factual | 0.95 | Verifiable facts can be highly certain |
| Technical | 0.90 | Technical analysis has some inherent uncertainty |
| Creative | 0.85 | Creative work is subjective |
| Judgment | 0.80 | Value judgments vary by perspective |
| Strategic | 0.70 | Strategy involves unpredictable futures |
| Default | 0.85 | When classification is uncertain |

### Confidence

The final confidence score is:

```
confidence = min(domain_cap(intent) * panel_agreement, rigor)
```

For example:

| Question type | Verdicts | Confidence |
|---------------|----------|------------|
| Technical | sound, minor | 0.90 × 0.9 = 81% |
| Factual | sound, sound | 0.95 × 1.0 = 95% |
| Strategic | minor, major | 0.70 × 0.65 = 46% |

Even unanimous agreement can't claim more than 70% confidence on a strategic question: the domain cap limits it. When no challenger gives a verdict, panel agreement counts as full and confidence is `min(domain_cap, rigor)`.

### Intent classification

During the COMMIT phase, the cheapest available model classifies the question's intent. The classification determines which domain cap applies, and the intent, category and genus are saved with the decision. If classification fails, the default cap applies. Examples:

- "What year was Python released?" -- factual (cap: 0.95)
- "Should I use PostgreSQL or MongoDB?" -- technical (cap: 0.90)
- "Write a poem about the ocean" -- creative (cap: 0.85)
- "Is remote work better than office work?" -- judgment (cap: 0.80)
- "Should we expand into the European market?" -- strategic (cap: 0.70)

## Calibration

Calibration measures whether confidence scores are accurate over time. A well-calibrated system means:

- Decisions with 90% confidence should be correct ~90% of the time
- Decisions with 70% confidence should be correct ~70% of the time

### Recording outcomes

To build calibration data, record whether decisions were correct:

**CLI**:
```bash
duh feedback <thread-id> success    # Decision was correct
duh feedback <thread-id> failure    # Decision was wrong
duh feedback <thread-id> partial    # Decision was partially correct
```

**Web UI**: Use the inline Pass/Partial/Fail buttons on the Threads page (/threads).

**API**:
```bash
curl -X POST http://localhost:8484/api/feedback \
  -H "Content-Type: application/json" \
  -d '{"thread_id": "abc123", "result": "success"}'
```

### ECE (Expected Calibration Error)

The calibration page shows ECE -- a single number that summarizes how well-calibrated the system is. Lower is better:

- **ECE < 0.05**: Excellent calibration
- **ECE 0.05--0.10**: Good calibration
- **ECE > 0.10**: Needs more data or model adjustment

ECE is computed by:
1. Bucketing decisions by confidence (e.g., 0.7--0.8)
2. Comparing mean predicted confidence to actual success rate in each bucket
3. Averaging the absolute difference, weighted by bucket size

### Viewing calibration

- **CLI**: `duh calibration` shows a table of calibration buckets
- **Web UI**: Visit `/calibration` for a visual calibration curve
- **API**: `GET /api/calibration` returns bucket data

## Related

- [How Consensus Works](how-consensus-works.md) -- The deliberation process that produces rigor scores
- [Web UI](../web-ui.md) -- Calibration page and batch feedback
