# SettleSense synthetic intelligence experiments

Everything in this directory uses generated records. The scores below describe this simulator and do not estimate the performance of a settlement system on real trades.

## Install the optional dependencies

From the project root in PowerShell, after stopping a running API or worker if Windows reports a locked executable:

```powershell
python -m pip install torch==2.10.0 --index-url https://download.pytorch.org/whl/cpu
python -m pip install -e ".[dev,ml,llm]"
```

The first command installs the CPU-only PyTorch build. The second installs the project, tests, tree models, explainability, and Hugging Face fine-tuning libraries. Model weights, datasets, and reports are written below `ml/artifacts/` and are ignored by Git.

## Timestamp-safe settlement risk

`settlesense.intelligence.features.build_feature_frame` generates three prediction snapshots per trade: confirmation, instruction matching, and pre-settlement. Features use only information available at each snapshot. Historical outcome rates and NetworkX relationships are added only from earlier resolved weekly cohorts. `scenario`, outcome, reason code, and label are excluded from model inputs. Labels become available at 18:00 on the synthetic settlement date.

Run the reproducible five-seed comparison at each stage:

```powershell
python -m ml.train_risk --trades 15600 --seeds 42 43 44 45 46
```

The script uses chronological train/validation/test cohorts, discards training labels that resolve after their cutoff, and reports a stage-aware rules baseline beside Logistic Regression, Random Forest, and XGBoost. Candidate thresholds are selected on validation data; results include held-out precision, recall, F1, PR-AUC, ROC-AUC, expected calibration error, Brier score, and false-positive rate with the mean, sample standard deviation, and range across seeds. It evaluates core and graph-augmented inputs, retaining graph features only when validation PR-AUC improves on at least 80% of seeds and the mean gain is positive. It saves selected artifacts and the multi-seed report under `ml/artifacts/risk/`.

### Synthetic outcome assumptions

Outcomes are synthetic assumptions, not empirical settlement probabilities. The generator uses a logistic failure probability with an intercept of -3.2 and the following log-odds additions: cash shortfall ×1.8, securities shortfall ×1.8, unmatched instructions ×1.4, counterparty unreliability ×2.0, value pressure ×0.25, deadline pressure ×0.45, combined shortfall/deadline interaction ×0.8, mismatch/unreliability interaction ×0.7, and the counterparty-delay scenario ×0.8. Value pressure is `clip((log10(trade_value) - 4.4) / 2.3, 0, 1)`; deadline pressure is `clip(1 - hours_to_settlement / 72, 0, 1)`. Independent per-trade Gaussian noise has standard deviation 0.55. For a non-failure, the trade settles; for a failure, a separate logistic delay draw distinguishes `delayed` from `failed`. The delay draw uses intercept -1.8, unreliability ×2.0, deadline pressure ×1.1, and mismatch ×0.7.

Counterparties receive a hidden reliability value seeded by the experiment and counterparty ID. It starts uniformly in [0.72, 0.94) and follows a Gaussian random walk every 91 days (standard deviation 0.025), clipped to [0.55, 0.99]. This state affects outcome generation only; it is omitted from generated public records and model inputs. Shortfall scenarios start underfunded, but may still settle, representing a synthetic cure before the deadline. Other scenarios may fail despite full funding. The market calendar ignores holidays; deadline effects are normalized against a 72-hour reference. All coefficients, scenario frequencies, recovery mechanics, and noise distributions are modeling choices and not fitted estimates.

The rules baseline flags any observable cash or securities coverage ratio below 1, or known unmatched instructions. It is a binary heuristic, not a calibrated probability. If a classifier does not beat this rule consistently on held-out seeds, the report must be read as “the tested ML did not beat the rules baseline.” Do not interpret these synthetic scores as evidence of real-world predictive performance. Review `evaluation.json` for per-seed outcomes, all candidates, split sizes, calibration metrics, and graph-retention decisions.

### Recorded five-seed run

Measured locally with 15,600 generated trades per seed (46,800 point-in-time rows per seed), seeds 42–46, and the chronological test partitions. Values below are mean ± sample standard deviation across the five test sets. Model rows use core features so the rule and classifiers are directly comparable; the report also contains the graph variants.

| Stage | Candidate | PR-AUC | F1 | Brier |
| --- | --- | ---: | ---: | ---: |
| Confirmation | Rules | 0.147 ± 0.012 | 0.263 ± 0.011 | 0.194 ± 0.007 |
| Confirmation | Logistic Regression | 0.190 ± 0.018 | 0.255 ± 0.024 | 0.231 ± 0.018 |
| Confirmation | Random Forest | 0.147 ± 0.018 | 0.212 ± 0.025 | 0.129 ± 0.017 |
| Confirmation | XGBoost | 0.160 ± 0.018 | 0.224 ± 0.024 | 0.193 ± 0.046 |
| Instructions | Rules | 0.159 ± 0.013 | 0.294 ± 0.015 | 0.231 ± 0.005 |
| Instructions | Logistic Regression | 0.198 ± 0.020 | 0.280 ± 0.027 | 0.223 ± 0.018 |
| Instructions | Random Forest | 0.163 ± 0.023 | 0.229 ± 0.021 | 0.127 ± 0.015 |
| Instructions | XGBoost | 0.171 ± 0.021 | 0.253 ± 0.030 | 0.195 ± 0.045 |
| Pre-settlement | Rules | 0.189 ± 0.014 | 0.348 ± 0.015 | 0.181 ± 0.006 |
| Pre-settlement | Logistic Regression | 0.342 ± 0.022 | 0.340 ± 0.025 | 0.198 ± 0.019 |
| Pre-settlement | Random Forest | 0.305 ± 0.026 | 0.268 ± 0.035 | 0.116 ± 0.016 |
| Pre-settlement | XGBoost | 0.329 ± 0.013 | 0.304 ± 0.018 | 0.177 ± 0.049 |

The measured positive label rate was 11.0%. Logistic Regression ranked risk better by PR-AUC than the rule baseline in this run, but the rule had higher F1 at all three stages. No classifier consistently dominates the rule across ranking, thresholded F1, and calibration; SettleSense therefore does not claim that ML is better overall. Random Forest had the lowest Brier score among the core classifiers at each stage, while calibration error remained material. Graph inputs were retained only for pre-settlement under the stated validation rule. These comparisons describe this synthetic generator and are not evidence of real-settlement performance.

## Structured exception assistant

`ml.exception_dataset` creates balanced synthetic evidence for four categories: insufficient cash, insufficient securities, instruction mismatch, and counterparty delay. The category is held out of the evidence input. `ml.exception_schema.ExceptionInterpretation` rejects unknown categories, extra fields, and malformed extraction results. The generated examples and model weights stay in ignored artifacts.

The chosen base model is [SmolLM2-135M-Instruct](https://huggingface.co/HuggingFaceTB/SmolLM2-135M-Instruct). Its model card lists Apache-2.0. Fine-tune and compare it with the untouched base model on the same held-out records:

```powershell
$env:HF_HOME = (Join-Path (Get-Location) 'ml\artifacts\hf-cache')
python -m ml.train_exception_lora --per-category 30 --epochs 1 --seed 42
```

The script records macro-F1, schema-validity rate, exact extraction accuracy, unsupported extracted-field rate, and generation latency for the base and LoRA adapter when it completes. On the current workstation, the SmolLM2 weights downloaded, but even a single CPU optimizer update did not finish within several minutes and was stopped. No adapter or base-versus-LoRA evaluation report was produced in this phase. The command above is ready to retry; generated data and the base model cache are already local. Any eventual two-examples-per-category result is only an execution smoke test and too small for a model-quality claim. The unsupported-claim metric checks extracted fields against provided evidence and does not certify free-form summaries or suggested actions. The LLM is an analyst aid and must never produce or override the numeric settlement-risk score.

Model and evaluation files are generated locally at `ml/artifacts/exception-lora/`. No trained weights or synthetic records are committed.
