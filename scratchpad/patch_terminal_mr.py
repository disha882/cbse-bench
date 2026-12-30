p='terminal_monitor.py'
s=open(p).read()
old='''    # Manual-review recovery summary (GLM 5.3 Flash production grades)
    glm_mr_dir = DATA / "grades" / "glm-5.3-flash" / "gemini-3.5-flash-lite_initial"
    glm_mr_scores = load_jsonl(glm_mr_dir / "scores.jsonl")
    glm_mr_audit = load_jsonl(glm_mr_dir / "manual_review_audit.jsonl")
    original_mr_count = len(glm_mr_audit) if glm_mr_audit else sum(1 for r in glm_mr_scores if r.get("review_status") == "manual_review")
    retried_cases = sum(1 for r in glm_mr_scores if r.get("manual_review_retried"))
    resolved_cases = sum(1 for r in glm_mr_scores if r.get("manual_review_retried") and r.get("counts_toward_performance") is True)
    remaining_mr = sum(1 for r in glm_mr_scores if r.get("review_status") == "manual_review")
    valid_mr = sum(1 for r in glm_mr_scores if r.get("counts_toward_performance") is True)
    total_mr = len(glm_mr_scores)
    valid_coverage_mr = (valid_mr / total_mr * 100.0) if total_mr else 0.0
    print("MANUAL-REVIEW RECOVERY (GLM 5.3 Flash)")
    print("-" * 78)
    print(f"  Original manual-review count: {original_mr_count}")
    print(f"  Retried cases: {retried_cases}")
    print(f"  Successfully resolved: {resolved_cases}")
    print(f"  Remaining manual-review: {remaining_mr}")
    print(f"  Valid grading coverage: {valid_mr}/{total_mr} = {valid_coverage_mr:.2f}%")
    print()
'''
new='''    # Manual-review recovery summary (GLM 5.3 Flash production grades, all models)
    mr_dirs = sorted((DATA / "grades" / "glm-5.3-flash").glob("*_initial"))
    all_mr_scores = []
    all_mr_audit = []
    for d in mr_dirs:
        all_mr_scores.extend(load_jsonl(d / "scores.jsonl"))
        all_mr_audit.extend(load_jsonl(d / "manual_review_audit.jsonl"))
    original_mr_count = len(all_mr_audit) if all_mr_audit else sum(1 for r in all_mr_scores if r.get("review_status") == "manual_review")
    retried_cases = sum(1 for r in all_mr_scores if r.get("manual_review_retried"))
    resolved_cases = sum(1 for r in all_mr_scores if r.get("manual_review_retried") and r.get("counts_toward_performance") is True)
    remaining_mr = sum(1 for r in all_mr_scores if r.get("review_status") == "manual_review")
    valid_mr = sum(1 for r in all_mr_scores if r.get("counts_toward_performance") is True)
    total_mr = len(all_mr_scores)
    valid_coverage_mr = (valid_mr / total_mr * 100.0) if total_mr else 0.0
    print("MANUAL-REVIEW RECOVERY (GLM 5.3 Flash, all production models)")
    print("-" * 78)
    print(f"  Original manual-review count: {original_mr_count}")
    print(f"  Retried cases: {retried_cases}")
    print(f"  Successfully resolved: {resolved_cases}")
    print(f"  Remaining manual-review: {remaining_mr}")
    print(f"  Valid grading coverage: {valid_mr}/{total_mr} = {valid_coverage_mr:.2f}%")
    print()
'''
assert old in s
s=s.replace(old,new)
open(p,'w',newline='').write(s)
print('done')
