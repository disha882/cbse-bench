"""Ensure checkpoint-aware commands retain successful recovery answers."""
import ea465_generation_resume as resume


def test_resume_commands_skip_success_and_prioritize_main():
    report = resume.render()
    assert "Main remaining: 266." in report
    assert "Held-out remaining: 9." in report
    assert report.index("gemma-4-26b / main") < report.index("gemma-4-26b / heldout")
    gemma = report.split("## gemma-4-26b / main", 1)[1].split("## ", 1)[0]
    assert "--resume" in gemma and "--retry-failed --retry-truncated" in gemma
    assert "41 remaining (5 usable recovered, 1 failed/empty)" in gemma
    assert "gpt-oss-120b / main" not in report
