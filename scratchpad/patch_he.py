import re
from pathlib import Path

p = Path("human_eval_app.py")
s = p.read_text(encoding="utf-8")

start_marker = '    with right:\n        st.subheader("Official marking scheme (step-wise)")'
end_marker = '        if item.get("accepts_other_relevant"):'

i = s.index(start_marker)
j = s.index(end_marker)

new_block = '''    with right:
        st.subheader("Official marking scheme (step-wise)")

        # Determine which internal-choice alternative was attempted.
        # For OR questions, the model may have attempted only one alternative.
        rules = item.get("rules", []) or []
        choice_groups = group_steps_by_choice(item.get("marking_scheme", []))
        is_or = len(choice_groups) > 1 and any(k not in ("-", "") for k in choice_groups)
        attempted = st.selectbox(
            "Attempted alternative (OR questions)",
            options=["a", "b", "both"] if is_or else ["common"],
            index=0,
            key=f"attempted_{item['eval_id']}",
            help="For internal-choice questions, select the alternative the model attempted. "
                 "Unattempted alternatives are marked not applicable (not zero).",
        ) if is_or else "common"

        def _show_steps(choice_filter, steps_list):
            header = "| Step | Part | Criterion | Max marks |"
            sep = "|---|---|---|---|"
            lines = [header, sep]
            for idx, s in steps_list:
                crit = render_math_text(s.get("step", ""), for_table=True)
                crit = crit.replace("|", "\\\\|")
                lines.append(f"| {idx} | {s.get('part', '')} | {crit} | {s.get('marks', 0)} |")
            st.markdown("\\n".join(lines))

        # Shared (common) rubric criteria and steps (choice "" or "-").
        common_steps = [(i, s) for i, s in enumerate(item.get("marking_scheme", []))
                        if (s.get("choice") or "") in ("", "-")]
        if common_steps:
            st.markdown("**Common / shared steps**")
            _show_steps("common", common_steps)

        # Rubric criteria (Content, Organisation, Accuracy, Expression, Format) shown once.
        rubric_rules = [r for r in rules if r.get("kind") == "rubric"]
        # de-duplicate rubric criteria by (choice, label)
        seen_rubric = set()
        unique_rubrics = []
        for r in rubric_rules:
            ch = r.get("choice", "") or "-"
            key = (ch, str(r.get("label", "")).strip().lower())
            if key in seen_rubric:
                continue
            seen_rubric.add(key)
            unique_rubrics.append(r)
        if unique_rubrics:
            st.markdown("**Rubric criteria (scored once)**")
            rheader = "| Criterion | Choice | Max marks | Partial-credit condition |"
            rsep = "|---|---|---|---|"
            rlines = [rheader, rsep]
            for r in unique_rubrics:
                ch = r.get("choice", "") or "Common"
                label = r.get("label", "Rubric")
                marks = r.get("marks", r.get("cap", 0))
                # partial-credit condition from scheme_rule if present
                cond = (item.get("scheme_rule") or "").strip()
                cond = cond if cond else "Official partial-credit rule applies (see scheme)."
                cond = render_math_text(cond, for_table=True).replace("|", "\\\\|")
                rlines.append(f"| {label} | {ch} | {marks} | {cond} |")
            st.markdown("\\n".join(rlines))

        # OR alternatives: show only applicable one; mark others not applicable.
        if is_or:
            for choice in ("a", "b"):
                alt_steps = [(i, s) for i, s in enumerate(item.get("marking_scheme", []))
                             if (s.get("choice") or "") == choice]
                if not alt_steps:
                    continue
                applicable = (attempted in (choice, "both"))
                status = "" if applicable else " (not applicable - unattempted)"
                st.markdown(f"**Choice {choice.upper()}{status}**")
                if applicable:
                    _show_steps(choice, alt_steps)
                else:
                    st.caption("Not attempted: do not score; do not add marks from this alternative.")

        if item.get("accepts_other_relevant"):
            st.info("Other relevant points may be credited.")
'''

s = s[:i] + new_block + s[j:]
p.write_text(s, encoding="utf-8")
print("done")