"""Optional IT/EN voice sample generator using the selected qualified profile (single model load)."""
import json
import sys

from studio98.qualify import generate_optional_samples


def main() -> int:
    quant = sys.argv[1] if len(sys.argv) > 1 and sys.argv[1] in {"6bit", "4bit"} else None
    receipt = generate_optional_samples(quantization=quant)
    print(json.dumps(receipt))
    return 0 if receipt.get("available") else 1


if __name__ == "__main__":
    raise SystemExit(main())
