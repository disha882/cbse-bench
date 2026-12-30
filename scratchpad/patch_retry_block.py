p='auto_marker.py'
lines=open(p).read().splitlines()
start=next(i for i,l in enumerate(lines) if l.strip()=='if args.retry_manual_review:')
end=next(i for i in range(start,len(lines)) if lines[i].strip()=='questions = [q for q in all_questions if q.get("id") in manual_ids]')
# replace start..end inclusive
new_block='''    if args.retry_manual_review:

        # Do not interfere with an active evaluation using the same output directory.
        lock_path = out_dir / "run.lock"
        if lock_path.exists():
            try:
                _ld = json.loads(lock_path.read_text(encoding="utf-8"))
                _pid = _ld.get("pid")
                if _pid is not None:
                    os.kill(int(_pid), 0)
                    print("error: active evaluation detected in output directory; refusing retry")
                    return 2
            except (OSError, ProcessLookupError, ValueError):
                pass
            except Exception:
                pass

        if not scores_path.exists() or not checkpoint_path.exists():
            print("error: --retry-manual-review requires an existing run with scores.jsonl and checkpoint.json")
            return 2

        current_scores = load_jsonl(scores_path) if scores_path.exists() else []

        if args.dry_run:
            manual_ids = {r.get("question_id") or r.get("id") for r in current_scores
                          if r.get("review_status") == "manual_review"
                          and not r.get("manual_review_retried")}
            original_manual_by_qid = {}
        else:
            audit_path = out_dir / "manual_review_audit.jsonl"
            if audit_path.exists():
                audit_manual = load_jsonl(audit_path)
                current_ids = {r.get("question_id") or r.get("id") for r in current_scores}
                for ar in audit_manual:
                    aqid = ar.get("question_id") or ar.get("id")
                    if aqid not in current_ids:
                        current_scores.append(ar)
                        current_ids.add(aqid)

            original_manual = [r for r in current_scores
                               if r.get("review_status") == "manual_review"
                               and not r.get("manual_review_retried")]

            original_manual_by_qid = {
                (r.get("question_id") or r.get("id")): r for r in original_manual
            }

            if original_manual and not audit_path.exists():
                write_scores(audit_path, original_manual)

            if audit_path.exists():
                existing_audit = load_jsonl(audit_path)
                audit_ids = {r.get("question_id") or r.get("id") for r in existing_audit}
                missing_audit = [r for r in original_manual
                                 if (r.get("question_id") or r.get("id")) not in audit_ids]
                if missing_audit:
                    write_scores(audit_path, existing_audit + missing_audit)

            successful_scores = [r for r in current_scores
                                 if not (r.get("review_status") == "manual_review"
                                         and not r.get("manual_review_retried"))]

            successful_ids = {r.get("question_id") or r.get("id") for r in successful_scores
                              if r.get("counts_toward_performance") is True}

            cleaned_scores = deduplicate_scores(current_scores)
            write_scores(scores_path, cleaned_scores)
            all_score_records = list(cleaned_scores)

            manual_ids = {r.get("question_id") or r.get("id") for r in cleaned_scores
                          if r.get("review_status") == "manual_review"
                          and not r.get("manual_review_retried")}

            # Preserve completed checkpoint IDs unrelated to this retry.
            try:
                _cp_existing = json.loads(checkpoint_path.read_text(encoding="utf-8"))
                existing_completed = set(_cp_existing.get("completed", []) or [])
            except Exception:
                existing_completed = set()
            completed = (existing_completed - set(manual_ids)) | set(successful_ids)

            cp = {"completed": sorted(completed), "cumulative_cost_usd": cumulative_cost,
                  "cumulative_tokens": cumulative_tokens, "benchmark_hash": hashes["benchmark.jsonl"],
                  "marking_hash": hashes["marking_schemes.jsonl"], "judge_model": args.judge_model}
            write_checkpoint(checkpoint_path, cp)

        questions = [q for q in all_questions if q.get("id") in manual_ids]
'''
# replace slice
lines[start:end+1]=new_block.splitlines()
open(p,'w',newline='').write('\n'.join(lines)+'\n')
print('done')
