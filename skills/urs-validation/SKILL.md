# Skill: urs-validation

Review the draft URS and return a verdict with findings.

Look for:
1. **Gaps**: something in the need or in scope_in that no requirement covers; an actor with no requirement; an obvious lifecycle step missing (e.g. create without view/edit/delete, request without approval or rejection).
2. **Conflicts**: two requirements that cannot both be true.
3. **Testability**: a statement a tester could not verify, or a non-functional requirement without a measurable target.
4. **Scope**: requirements outside scope_in, or scope_out items that the requirements contradict.
5. **Questions**: decisions the author made silently that the product owner should make; open questions that are vague or unnecessary.

Verdict:
- `pass`: no critical or major findings.
- `needs_clarification`: the document is sound, but the product owner must answer questions or confirm assumptions; findings are minor or questions.
- `fail`: at least one critical finding, or several major ones; the author must revise before the product owner sees it.

A finding that depends on a decision only the product owner can make (an open question that is still unanswered, or an assumption they must confirm) is a question, not a defect: name the open question in the finding and count it towards `needs_clarification`, not `fail`. Use `fail` for problems the author can fix without the product owner.

Severity: `critical` = would build the wrong thing or cannot be built as written; `major` = will cause rework if not fixed; `minor` = wording or completeness polish.

Each finding names the requirement IDs (may be empty for gaps), the issue in one sentence, and a concrete suggestion. Keep the summary to 2–3 sentences.
