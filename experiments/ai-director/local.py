"""Offline C1 generator. The scorer and the rule engine are separate processes."""
import argparse
import hashlib
import json
from pathlib import Path
from time import perf_counter

from llama_cpp import Llama

HERE = Path(__file__).resolve().parent
INPUT = HERE.parents[1] / "eval/inputs.jsonl"


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("model", type=Path)
    parser.add_argument("raw", type=Path)
    parser.add_argument("--ranked", action="store_true")
    args = parser.parse_args()
    prompt = (HERE / "prompt.txt").read_text(encoding="utf8")
    schema = json.loads((HERE / "schema.json").read_text(encoding="utf8"))
    if args.ranked:
        prompt += (HERE / "ranked.txt").read_text(encoding="utf8")
    model = Llama(model_path=str(args.model), n_ctx=4096, n_threads=6,
                  n_gpu_layers=0, chat_format="chatml", verbose=False)
    with args.raw.open("x", encoding="utf8") as out:
        for line in INPUT.read_text(encoding="utf8").splitlines():
            row = json.loads(line)
            payload = {k: row[k] for k in ("brief", "segments", "context") if k in row}
            if args.ranked:
                ids = [p[0] for p in row["segments"]]
                values = list(range(-len(ids), len(ids)+1))
                schema = {"type": "object", "additionalProperties": False,
                          "properties": {k: {"type": "integer", "enum": values} for k in ids},
                          "required": ids}
            messages = [{"role": "system", "content": prompt},
                        {"role": "user", "content": json.dumps(payload, ensure_ascii=False)}]
            start = perf_counter()
            result = model.create_chat_completion(
                messages=messages, temperature=0, seed=42, max_tokens=256,
                response_format={"type": "json_object", "schema": schema})
            choice = result["choices"][0]
            record = dict(id=row["id"], digest=hashlib.sha256(line.encode()).hexdigest(),
                          encoding="ranked" if args.ranked else "arrays",
                          response=choice["message"]["content"], finish=choice["finish_reason"],
                          usage=result["usage"], seconds=round(perf_counter() - start, 3))
            print(json.dumps(record, ensure_ascii=False), file=out, flush=True)


if __name__ == "__main__":
    main()
