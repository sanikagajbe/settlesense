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

Train and evaluate the six model/feature combinations at each stage:

```powershell
python -m ml.train_risk --trades 15600 --seed 42
```

The script uses chronological train/validation/test cohorts, discards training labels that resolve after their cutoff, selects the classifier and threshold using validation PR-AUC/F1, and reports held-out precision, recall, F1, PR-AUC, ROC-AUC, calibration error, Brier score, false-positive rate, confusion matrix, and global SHAP attribution. It saves model artifacts and a full candidate report under `ml/artifacts/risk/`.

### Recorded run

Seed 42 generated 15,600 trades and 46,800 stage rows. The chronological holdout contains 3,200 rows per stage. Test results for each stage's validation-selected model:

| Stage | Selected model | Graph features | Precision | Recall | F1 | PR-AUC | ROC-AUC | FPR | Brier |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Confirmation | XGBoost | Yes | 1.000 | 0.587 | 0.740 | 0.756 | 0.788 | 0.000 | 0.118 |
| Instructions | XGBoost | No | 0.967 | 0.827 | 0.892 | 0.904 | 0.917 | 0.010 | 0.053 |
| Pre-settlement | Random forest | No | 1.000 | 0.828 | 0.906 | 0.906 | 0.914 | 0.000 | 0.054 |

These are single-seed simulator results. The class rate is about 25%, and several simulator scenarios encode strong signals in cash, securities, and instruction fields. A zero false-positive rate at a validation-selected threshold does not imply safe production behavior. Calibration is imperfect, especially at confirmation (ECE 0.140). Graph features changed validation PR-AUC only slightly at confirmation (+0.003 for XGBoost) and did not improve the selected later-stage models. Review `evaluation.json` for all candidates, class rates, split counts, confusion matrices, calibration metrics, and SHAP-ranked features.

## Structured exception assistant

`ml.exception_dataset` creates balanced synthetic evidence for four categories: insufficient cash, insufficient securities, instruction mismatch, and counterparty delay. The category is held out of the evidence input. `ml.exception_schema.ExceptionInterpretation` rejects unknown categories, extra fields, and malformed extraction results. The generated examples and model weights stay in ignored artifacts.

The chosen base model is [SmolLM2-135M-Instruct](https://huggingface.co/HuggingFaceTB/SmolLM2-135M-Instruct). Its model card lists Apache-2.0. Fine-tune and compare it with the untouched base model on the same held-out records:

```powershell
$env:HF_HOME = (Join-Path (Get-Location) 'ml\artifacts\hf-cache')
python -m ml.train_exception_lora --per-category 30 --epochs 1 --seed 42
```

The script records macro-F1, schema-validity rate, exact extraction accuracy, unsupported extracted-field rate, and generation latency for the base and LoRA adapter when it completes. On the current workstation, the SmolLM2 weights downloaded, but even a single CPU optimizer update did not finish within several minutes and was stopped. No adapter or base-versus-LoRA evaluation report was produced in this phase. The command above is ready to retry; generated data and the base model cache are already local. Any eventual two-examples-per-category result is only an execution smoke test and too small for a model-quality claim. The unsupported-claim metric checks extracted fields against provided evidence and does not certify free-form summaries or suggested actions. The LLM is an analyst aid and must never produce or override the numeric settlement-risk score.

Model and evaluation files are generated locally at `ml/artifacts/exception-lora/`. No trained weights or synthetic records are committed.
