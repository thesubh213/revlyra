# Quickstart

Get from an empty directory to a scored review, then learn where to go next.
Every command below is copy-pasteable.

## 1. Install

Node.js 22.13+ or 24 LTS.

```bash
npm install revlyra
```

## 2. Initialize

```bash
npx revlyra init
```

This creates:
- `.env.local` — a 30-day dev license, HMAC pepper, admin key, tenant API key
- `.revlyra/config.json` — runtime configuration
- `.revlyra/revlyra.db` — SQLite database
- an audit-logged tenant API key (printed once; store it)

Load the environment in your shell:

```bash
# macOS / Linux
set -a && source .env.local && set +a

# Windows PowerShell
Get-Content .env.local | ForEach-Object {
  if ($_ -match '^([^#=]+)=(.*)$') { [Environment]::SetEnvironmentVariable($matches[1], $matches[2]) }
}
```

## 3. Analyze one review

```bash
npx revlyra analyze \
  --text "The 12mm chuck holds bits securely and the battery lasted about four hours." \
  --rating 4 --item drill-1 --reviewer user-1
```

You get a fused `score`, a `band`, a `decision`, a `confidence`, the reason
codes that fired, and (when the model ships calibration) a conformal block and
a triage block.

Try a suspicious one:

```bash
npx revlyra analyze \
  --text "Best product ever!!! Works perfectly and the quality is amazing. Highly recommend!" \
  --rating 5 --item drill-1 --reviewer burner-9
```

## 4. Serve the API

```bash
npx revlyra serve
```

Analyze through HTTP:

```bash
curl -X POST http://127.0.0.1:8787/v1/reviews/analyze \
  -H "Authorization: Bearer $REVLYRA_API_KEY" \
  -H "Content-Type: application/json" \
  -d '{
    "review": {
      "itemId": "drill-1",
      "reviewerId": "user-1",
      "rating": 5,
      "text": "Best product ever!!! Works perfectly and the quality is amazing.",
      "submittedAt": "2026-12-01T10:00:00Z"
    }
  }'
```

Health check:

```bash
curl http://127.0.0.1:8787/v1/health
```

## 5. Run the Python console (optional)

The backend is a self-contained FastAPI service with the trained model and a
management console.

```bash
cd backend
python -m venv .venv
source .venv/bin/activate        # Windows: .\.venv\Scripts\activate
pip install -r requirements.txt
python -m uvicorn app.main:app --host 127.0.0.1 --port 8000
```

Open <http://127.0.0.1:8000>. The first start seeds 500 demo reviews covering
all 47 fixture types. Useful pages:

| Page     | What it shows                                                  |
| -------- | -------------------------------------------------------------- |
| Overview | volume, bands, reason codes, family scores, human load         |
| Queue    | open decisions sorted by risk                                  |
| Triage   | open decisions sorted by information value (uncertainty-aware) |
| Reviews  | full ledger with filters                                       |
| Model    | held-out metrics, curves, ensemble, conformal, drift           |
| Dataset  | fixture coverage and split sizes                               |
| Lab      | score an ad-hoc review with context toggles                    |

API docs: <http://127.0.0.1:8000/docs>.

## Reading the result

| Field                     | How to use it                                                                                                  |
| ------------------------- | -------------------------------------------------------------------------------------------------------------- |
| `score`                   | Rank risk. Do not read it as P(fraud).                                                                         |
| `band`                    | Coarse UI grouping: low / medium / high / critical.                                                            |
| `decision`                | The policy action. `hold` and `escalate` need a human.                                                         |
| `confidence`              | How much to trust _this_ decision. Low confidence with a high score means review the evidence, not the number. |
| `conformal.predictionSet` | `["manipulation"]` = clean excluded at alpha. `["clean","manipulation"]` = inconclusive; route to a human.     |
| `triage.reasons`          | Why this review is in the human queue now.                                                                     |
| `reasons`                 | Stable codes with contribution, severity, confidence, evidence.                                                |
| `contributions`           | Signed feature contributions for the linear model component.                                                   |

## Common tasks

### Change policy strictness

```bash
npx revlyra analyze --text "..." --rating 3 --policy strict
```

Presets: `balanced`, `strict`, `lenient`, `marketplace`, `local-business`,
`app-store`, `travel`.

### Ingest a file, scan, and select reviews

```bash
npx revlyra source add --kind files --file reviews.json
npx revlyra source test <source-id>
npx revlyra scan --source <source-id>
npx revlyra select --item drill-1 --limit 10
```

### Produce a statement of reasons

```bash
npx revlyra statement-of-reasons <review-id>
```

### Inspect the audit chain

```bash
npx revlyra audit verify
```

### Retrain the Python model

```bash
cd backend
python scripts/train.py --quick    # smoke
python scripts/train.py            # full
```

### Recheck fixture coverage

```bash
cd backend
python scripts/inspect_types.py --per-type 8
```

## Where to go next

- [Engine and model](ENGINE.md) — how scoring, conformal control and triage work
- [Detector catalog](DETECTORS.md) — every reason code
- [Tuning](TUNING.md) — thresholds, weights, calibration, drift
- [API](API.md) — endpoint reference
- [Limitations](LIMITATIONS.md) — read before production
