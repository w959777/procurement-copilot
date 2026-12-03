import json

from review import ROOT, Purchase, assess, load_policy, search_clauses


def main():
    cases = json.loads((ROOT / "eval_cases.json").read_text(encoding="utf-8"))
    policy = load_policy()
    failures = 0
    for case in cases:
        if "query" in case:
            actual = [clause["id"] for clause in search_clauses(case["query"], policy)]
        else:
            result = assess(Purchase.model_validate(cases_input(case)), policy)
            actual = [result["outcome"], [item["clause_id"] for item in result["missing"]],
                      [source["id"] for source in result["sources"] if source["applicable"]]]
        passed = actual == case["expected"]
        failures += not passed
        print(f"{'PASS' if passed else 'FAIL'} {case['id']}")
        if not passed:
            print(f"  expected={case['expected']} actual={actual}")
    print(f"{len(cases) - failures}/{len(cases)} cases passed")
    return int(bool(failures))


def cases_input(case):
    baseline = {"title": "采购申请", "category": "equipment", "amount": 9999,
                "purpose": "更换设备", "quotes": 1, "handles_data": False,
                "data_review": False, "urgent": False}
    return {**baseline, **case["purchase"]}


if __name__ == "__main__":
    raise SystemExit(main())
