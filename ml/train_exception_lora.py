"""Fine-tune and compare a tiny LoRA exception interpreter on synthetic evidence."""

from __future__ import annotations

import json
import random
import re
import time
from pathlib import Path
from typing import Any

import numpy as np
import torch
from peft import LoraConfig, get_peft_model
from sklearn.metrics import f1_score
from transformers import AutoModelForCausalLM, AutoTokenizer

from ml.exception_dataset import CATEGORIES, build_dataset, render_prompt
from ml.exception_schema import ExceptionInterpretation

PROJECT_ROOT = Path(__file__).resolve().parents[1]
MODEL_ID = "HuggingFaceTB/SmolLM2-135M-Instruct"
ARTIFACT_DIR = PROJECT_ROOT / "ml" / "artifacts" / "exception-lora"


def _split(examples: list[dict[str, Any]], seed: int) -> tuple[list, list]:
    rng = random.Random(seed)
    train, test = [], []
    for category in CATEGORIES:
        group = [row for row in examples if row["target"]["category"] == category]
        rng.shuffle(group)
        boundary = int(len(group) * 0.8)
        train.extend(group[:boundary])
        test.extend(group[boundary:])
    rng.shuffle(train)
    rng.shuffle(test)
    return train, test


def _parse_json(text: str) -> dict[str, Any] | None:
    match = re.search(r"\{.*\}", text, flags=re.DOTALL)
    if match is None:
        return None
    try:
        value = json.loads(match.group(0))
    except json.JSONDecodeError:
        return None
    return value if isinstance(value, dict) else None


def _generate(model, tokenizer, rows: list[dict[str, Any]]) -> tuple[list, list[float]]:
    predictions, latencies = [], []
    model.eval()
    for row in rows:
        prompt = render_prompt(row["evidence"])
        encoded = tokenizer(prompt, return_tensors="pt", truncation=True, max_length=512)
        started = time.perf_counter()
        with torch.inference_mode():
            output = model.generate(
                **encoded,
                max_new_tokens=128,
                do_sample=False,
                pad_token_id=tokenizer.eos_token_id,
            )
        latencies.append((time.perf_counter() - started) * 1000)
        continuation = tokenizer.decode(
            output[0, encoded["input_ids"].shape[1] :], skip_special_tokens=True
        )
        predictions.append(_parse_json(continuation))
    return predictions, latencies


def _evaluate(rows: list[dict[str, Any]], predictions: list, latencies: list[float]) -> dict:
    truth = [row["target"]["category"] for row in rows]
    predicted = [item.get("category", "invalid") if item else "invalid" for item in predictions]
    schema_valid = []
    exact_extraction = []
    unsupported, claims = 0, 0
    for row, item in zip(rows, predictions, strict=True):
        parsed = None
        if item is not None:
            try:
                parsed = ExceptionInterpretation.model_validate(item)
            except Exception:
                pass
        schema_valid.append(parsed is not None)
        exact_extraction.append(
            bool(parsed and parsed.extracted.model_dump() == row["target"]["extracted"])
        )
        if item and isinstance(item.get("extracted"), dict):
            evidence = row["evidence"]
            supported = {
                "counterparty": evidence["counterparty"],
                "instrument": evidence["instrument"],
                "currency": evidence["currency"],
                "trade_value": evidence["trade_value"],
                "available_cash": evidence["cash_available"],
                "available_securities": evidence["securities_available"],
                "settlement_date": evidence["settlement_date"],
            }
            for key, value in item["extracted"].items():
                claims += 1
                unsupported += value != supported.get(key)
    return {
        "examples": len(rows),
        "macro_f1": float(f1_score(truth, predicted, labels=list(CATEGORIES), average="macro")),
        "schema_validity_rate": float(np.mean(schema_valid)),
        "exact_extraction_accuracy": float(np.mean(exact_extraction)),
        "unsupported_extracted_claim_rate": unsupported / claims if claims else 1.0,
        "latency_ms_mean": float(np.mean(latencies)),
        "latency_ms_p50": float(np.percentile(latencies, 50)),
        "latency_ms_p95": float(np.percentile(latencies, 95)),
    }


def run(*, per_category: int = 120, seed: int = 42, epochs: int = 1) -> dict:
    """Train one CPU LoRA adapter and evaluate the base model and adapter alike."""
    torch.set_num_threads(6)
    examples = build_dataset(per_category=per_category, seed=seed)
    train_rows, test_rows = _split(examples, seed)
    ARTIFACT_DIR.mkdir(parents=True, exist_ok=True)
    (ARTIFACT_DIR / "dataset.jsonl").write_text(
        "\n".join(json.dumps(row) for row in examples), encoding="utf-8"
    )
    tokenizer = AutoTokenizer.from_pretrained(MODEL_ID)
    if tokenizer.pad_token is None:
        tokenizer.pad_token = tokenizer.eos_token
    base_model = AutoModelForCausalLM.from_pretrained(MODEL_ID)
    base_model.config.use_cache = False
    model = get_peft_model(
        base_model,
        LoraConfig(
            r=8,
            lora_alpha=16,
            lora_dropout=0.05,
            target_modules=["q_proj", "v_proj"],
            task_type="CAUSAL_LM",
        ),
    )
    model.train()
    optimizer = torch.optim.AdamW(model.parameters(), lr=2e-4)
    for epoch in range(epochs):
        random.Random(seed + epoch).shuffle(train_rows)
        losses = []
        for start in range(0, len(train_rows), 4):
            batch = train_rows[start : start + 4]
            prompts = [render_prompt(row["evidence"]) for row in batch]
            targets = [
                json.dumps(row["target"], separators=(",", ":")) + tokenizer.eos_token
                for row in batch
            ]
            prompt_tokens = tokenizer(
                prompts, padding=True, truncation=True, max_length=512, return_tensors="pt"
            )
            target_tokens = tokenizer(
                targets, padding=True, truncation=True, max_length=256, return_tensors="pt"
            )
            input_ids, attention, labels = [], [], []
            for i in range(len(batch)):
                p = prompt_tokens["input_ids"][i][prompt_tokens["attention_mask"][i].bool()]
                t = target_tokens["input_ids"][i][target_tokens["attention_mask"][i].bool()]
                input_ids.append(torch.cat((p, t)))
                attention.append(torch.ones(len(p) + len(t), dtype=torch.long))
                labels.append(torch.cat((torch.full_like(p, -100), t)))
            pad_len = max(map(len, input_ids))
            ids = torch.full((len(batch), pad_len), tokenizer.pad_token_id, dtype=torch.long)
            masks = torch.zeros_like(ids)
            labs = torch.full_like(ids, -100)
            for i, (ids_row, mask_row, label_row) in enumerate(
                zip(input_ids, attention, labels, strict=True)
            ):
                ids[i, : len(ids_row)] = ids_row
                masks[i, : len(mask_row)] = mask_row
                labs[i, : len(label_row)] = label_row
            loss = model(input_ids=ids, attention_mask=masks, labels=labs).loss
            loss.backward()
            torch.nn.utils.clip_grad_norm_(model.parameters(), 1.0)
            optimizer.step()
            optimizer.zero_grad(set_to_none=True)
            losses.append(float(loss.detach()))
            if (start // 4 + 1) % 6 == 0:
                print(
                    f"epoch {epoch + 1}/{epochs}: step {start // 4 + 1}/"
                    f"{(len(train_rows) + 3) // 4}",
                    flush=True,
                )
        print(f"epoch {epoch + 1}/{epochs}: loss={np.mean(losses):.4f}", flush=True)
    model.save_pretrained(ARTIFACT_DIR / "adapter")
    model.config.use_cache = True
    base_model_for_eval = AutoModelForCausalLM.from_pretrained(MODEL_ID)
    eval_rows = test_rows[: min(12, len(test_rows))]
    base_predictions, base_latency = _generate(base_model_for_eval, tokenizer, eval_rows)
    del base_model_for_eval
    adapted_predictions, adapted_latency = _generate(model, tokenizer, eval_rows)
    report = {
        "synthetic_only": True,
        "model_id": MODEL_ID,
        "seed": seed,
        "per_category": per_category,
        "train_examples": len(train_rows),
        "test_examples": len(eval_rows),
        "epochs": epochs,
        "device": "cpu",
        "base": _evaluate(eval_rows, base_predictions, base_latency),
        "lora": _evaluate(eval_rows, adapted_predictions, adapted_latency),
        "limitation": (
            "Synthetic scenario templates; held-out examples share the generator and vocabulary."
        ),
    }
    (ARTIFACT_DIR / "evaluation.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    return report


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--per-category", type=int, default=120)
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--epochs", type=int, default=1)
    arguments = parser.parse_args()
    print(
        json.dumps(
            run(per_category=arguments.per_category, seed=arguments.seed, epochs=arguments.epochs),
            indent=2,
        )
    )
