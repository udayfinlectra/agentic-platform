"""Generate the detailed blueprint flow diagrams (hand-laid SVG).

Run:  python scripts/visual_blueprint.py
Out:  docs/images/visual/*.svg and docs/images/00-gated-workflow-overview.svg
"""

from __future__ import annotations

from html import escape
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "docs" / "images" / "visual"

STYLE = """
.p rect{fill:#EEEDFE;stroke:#534AB7}.p .t{fill:#3C3489}.p .u{fill:#534AB7}
.g rect{fill:#FAEEDA;stroke:#854F0B}.g .t{fill:#633806}.g .u{fill:#854F0B}
.e rect{fill:#FAECE7;stroke:#993C1D}.e .t{fill:#712B13}.e .u{fill:#993C1D}
.d rect{fill:#F1EFE8;stroke:#5F5E5A}.d .t{fill:#444441}.d .u{fill:#5F5E5A}
.k rect{fill:#E1F5EE;stroke:#0F6E56}.k .t{fill:#085041}.k .u{fill:#0F6E56}
.pill rect{fill:#FAEEDA;stroke:#854F0B}.pill text{fill:#633806;font-size:12px;font-weight:500}
.t{font-size:14px;font-weight:500}.u{font-size:12px}.n{font-size:12px;fill:#5F5E5A}
.m{font-size:12px;fill:#444441;font-family:Consolas,Menlo,monospace}.mh{font-size:14px;font-weight:500;fill:#444441}
.a{stroke:#73726c;stroke-width:1.5;fill:none}.da{stroke-dasharray:4 3}
"""
LEGEND = "Purple agents · teal skill sub-agents · amber human gates · coral exception gates · gray deterministic"


class Diagram:
    def __init__(self, title: str, desc: str, height: int, width: int = 680):
        self.title, self.desc, self.h, self.w = title, desc, height, width
        self.parts: list[str] = []

    def box(self, x, y, w, cls, title, *subs, h=None):
        h = h or (40 if not subs else 56 if len(subs) == 1 else 72)
        cx = x + w / 2
        if not subs:
            texts = f'<text class="t" x="{cx:g}" y="{y + h / 2 + 5:g}" text-anchor="middle">{escape(title)}</text>'
        else:
            texts = f'<text class="t" x="{cx:g}" y="{y + 23:g}" text-anchor="middle">{escape(title)}</text>'
            for i, s in enumerate(subs):
                texts += f'<text class="u" x="{cx:g}" y="{y + 43 + 16 * i:g}" text-anchor="middle">{escape(s)}</text>'
        self.parts.append(f'<g class="{cls}"><rect x="{x}" y="{y}" width="{w}" height="{h}" rx="8" stroke-width="0.5"/>{texts}</g>')
        return h

    def stage(self, x, y, w, title, sub, gate, cls="p"):
        """Stage box (84 high) with its review gate as an amber pill at the bottom."""
        cx = x + w / 2
        self.parts.append(
            f'<g class="{cls}"><rect x="{x}" y="{y}" width="{w}" height="84" rx="8" stroke-width="0.5"/>'
            f'<text class="t" x="{cx:g}" y="{y + 22:g}" text-anchor="middle">{escape(title)}</text>'
            f'<text class="u" x="{cx:g}" y="{y + 40:g}" text-anchor="middle">{escape(sub)}</text></g>'
            f'<g class="pill"><rect x="{x + 10}" y="{y + 52}" width="{w - 20}" height="22" rx="4" stroke-width="0.5"/>'
            f'<text x="{cx:g}" y="{y + 67:g}" text-anchor="middle">{escape(gate)}</text></g>'
        )

    def panel(self, x, y, w, h, title, lines):
        self.parts.append(
            f'<g class="d"><rect x="{x}" y="{y}" width="{w}" height="{h}" rx="12" stroke-width="0.5"/></g>'
            f'<text class="mh" x="{x + 16}" y="{y + 26}">{escape(title)}</text>'
            + "".join(f'<text class="m" xml:space="preserve" x="{x + 16}" y="{y + 52 + 20 * i}">{escape(l)}</text>' for i, l in enumerate(lines))
        )

    def arrow(self, *pts, dashed=False, head=True):
        d = "M" + " L".join(f"{x:g} {y:g}" for x, y in pts)
        cls = "a da" if dashed else "a"
        mk = ' marker-end="url(#arrow)"' if head else ""
        self.parts.append(f'<path d="{d}" class="{cls}"{mk}/>')

    def bus(self, from_xy, y, xs, to_y, dashed=()):
        """Line down from from_xy to y, across xs, and arrows down to to_y."""
        self.arrow(from_xy, (from_xy[0], y), head=False)
        self.arrow((min(xs), y), (max(xs), y), head=False)
        for x in xs:
            self.arrow((x, y), (x, to_y), dashed=x in dashed)

    def join(self, xs, from_y, y, to_xy):
        for x in xs:
            self.arrow((x, from_y), (x, y), head=False)
        self.arrow((min(xs), y), (max(xs), y), head=False)
        self.arrow((to_xy[0], y), to_xy)

    def note(self, x, y, text, anchor="middle"):
        self.parts.append(f'<text class="n" x="{x}" y="{y}" text-anchor="{anchor}">{escape(text)}</text>')

    def legend(self, y):
        self.note(self.w / 2, y, LEGEND)

    def svg(self) -> str:
        return (
            f'<svg xmlns="http://www.w3.org/2000/svg" width="{self.w}" height="{self.h}" viewBox="0 0 {self.w} {self.h}" '
            f'role="img" font-family="Segoe UI, Helvetica, Arial, sans-serif">\n'
            f"<title>{escape(self.title)}</title>\n<desc>{escape(self.desc)}</desc>\n"
            '<defs><marker id="arrow" viewBox="0 0 10 10" refX="8" refY="5" markerWidth="6" markerHeight="6" '
            'orient="auto-start-reverse"><path d="M2 1L8 5L2 9" fill="none" stroke="#73726c" stroke-width="1.5" '
            f'stroke-linecap="round" stroke-linejoin="round"/></marker>\n<style>{STYLE}</style></defs>\n'
            f'<rect width="{self.w}" height="{self.h}" fill="#ffffff"/>\n' + "\n".join(self.parts) + "\n</svg>\n"
        )


COLS = (40, 195, 350, 505)  # 4 columns, 135 wide
CX = tuple(x + 67.5 for x in COLS)


def row_of_stages(d, y, items, arrows=True):
    for i, (t, s, g) in enumerate(items):
        d.stage(COLS[i], y, 135, t, s, g)
        if arrows and i:
            d.arrow((COLS[i] - 20, y + 42), (COLS[i] - 2, y + 42))


def d1_end_to_end() -> Diagram:
    d = Diagram("End-to-end flow", "Every stage has its own review gate: intake, URS, requirements, architecture, plan, build stages, review, tests, package, security, performance, local acceptance, PR, delivery, infra, CI/CD, apply.", 1180)
    d.box(40, 30, 360, "d", "Stage P: Preflight", "Tools, auth, key, skills, repo, Docker")
    d.box(440, 30, 200, "e", "E4 Prerequisites", "Fix, then re-check")
    d.arrow((400, 58), (438, 58))
    d.arrow((220, 86), (220, 114))
    d.box(40, 116, 360, "p", "A11 Intake + A13 Context", "Repo state, memory, work type")
    d.box(440, 116, 200, "g", "G-INTAKE", "Type, branch name, scope")
    d.arrow((400, 144), (438, 144))
    d.bus((540, 172), 189, (110, 263, 416, 570), 204)
    for x, t, s in ((40, "W1 New project", "feature/initial-setup"), (193, "W2 Feature", "feature/<name>"),
                    (346, "W3 Bug fix", "bug_fix/<name>"), (500, "W4 Hot fix", "hot_fix/<name>")):
        d.box(x, 206, 140, "p", t, s)
    d.join((110, 263, 416, 570), 262, 277, (107.5, 290))
    row_of_stages(d, 292, (("URS", "A1 author, A2 validator", "G-URS"), ("Requirements", "A3 FR, NFR, AC", "G-REQ"),
                           ("Architecture", "A18 Architect", "G-ARCH · G-INT"), ("Plan", "A0 task DAG", "G-PLAN")))
    d.bus((572.5, 376), 390, (107.5, 262.5, 417.5, 572.5), 404)
    d.stage(40, 406, 135, "UX", "A4 screens", "G-UX")
    d.stage(195, 406, 135, "Backend", "A5 + sub-agents", "G-BE")
    d.stage(350, 406, 135, "Test authoring", "A9 from AC", "G-TESTS")
    d.stage(505, 406, 135, "Integration", "A19 mock-first", "G-INTB")
    d.arrow((107.5, 490), (107.5, 518))
    d.arrow((262.5, 490), (262.5, 518))
    d.stage(40, 520, 135, "UI", "A7 screens", "G-UI")
    d.stage(195, 520, 135, "Middleware", "A6 security, errors", "G-MW")
    d.join((107.5, 262.5, 417.5, 572.5), 604, 619, (340, 632))
    d.arrow((417.5, 490), (417.5, 604), head=False)
    d.arrow((572.5, 490), (572.5, 604), head=False)
    d.box(40, 634, 600, "d", "A16 Integrator", "All approved task and sub-agent branches merged into the topic branch")
    d.arrow((340, 690), (340, 705), (107.5, 705), (107.5, 718))
    for i, (t, sub, g) in enumerate((("Review", "A8 + scanners", "G-REVIEW"), ("Test run", "A9 full suite", "G-TESTRUN"),
                                     ("Package", "A10 + image scan", "G-PACKAGE"))):
        d.stage(COLS[i], 720, 135, t, sub, g)
        if i:
            d.arrow((COLS[i] - 20, 762), (COLS[i] - 2, 762))
    d.box(505, 720, 135, "d", "Local environment", "A17 compose up,", "smoke test", h=84)
    d.arrow((485, 762), (503, 762))
    d.bus((572.5, 804), 819, (107.5, 262.5), 832)
    d.stage(40, 834, 135, "Security tests", "A20 SAST, ZAP, authz", "G-SECURITY")
    d.stage(195, 834, 135, "Performance", "A21 k6, baseline", "G-PERF")
    d.stage(350, 834, 135, "Local acceptance", "you try the product", "G-LOCAL")
    d.stage(505, 834, 135, "Pull request", "agent raises it", "G-PR")
    d.arrow((330, 876), (348, 876))
    d.arrow((107.5, 918), (107.5, 933), (417.5, 933), (417.5, 920))
    d.arrow((485, 876), (503, 876))
    d.arrow((572.5, 918), (572.5, 948), (107.5, 948), (107.5, 960))
    d.stage(40, 962, 135, "Delivery", "infra and CI/CD?", "G-DELIVERY")
    d.stage(195, 962, 290, "W5 Infra ∥ W6 CI/CD", "Terraform (Docker) · GitHub Actions", "G-INFRA · G-CICD")
    d.arrow((175, 1004), (193, 1004))
    d.arrow((340, 1046), (340, 1061), (185, 1061), (185, 1074))
    d.box(40, 1076, 290, "g", "G-APPLY", "Apply on local Docker, smoke test")
    d.box(350, 1076, 290, "d", "A15 Memory Keeper", "After every stage and gate")
    d.arrow((330, 1104), (348, 1104))
    d.note(340, 1158, "W3/W4 replace URS…Plan with Bug investigation (G-BUG) and a scoped Fix (G-FIX) · E1–E6 can open anywhere")
    return d


def d2_intake() -> Diagram:
    d = Diagram("Preflight, intake and work types", "Preflight check groups, intake with context, G-INTAKE, and the six work-type agents with branch, base and PR target.", 730)
    d.box(40, 30, 600, "d", "Stage P: Preflight", "All checks run in parallel · nothing is installed automatically")
    d.bus((340, 86), 101, (110, 263, 416, 570), 114)
    for x, t, s in ((40, "Platform", "venv, Langflow, API key"), (193, "Git and GitHub", "git, gh login, scopes"),
                    (346, "Target repo", "access, clean, name free"), (500, "Docker, Terraform", "engine, compose, tf")):
        d.box(x, 116, 140, "d", t, s)
    for cx in (110, 263, 416, 570):
        d.arrow((cx, 172), (cx, 187), head=False)
    d.arrow((110, 187), (570, 187), head=False)
    d.arrow((220, 187), (220, 204))
    d.arrow((540, 187), (540, 204), dashed=True)
    d.box(40, 206, 360, "p", "A11 Intake + A13 Context", "Repo state, branches, open PRs, memory")
    d.box(440, 206, 200, "e", "E4 Prerequisites", "If any check fails")
    d.arrow((220, 262), (220, 290))
    d.box(40, 292, 600, "g", "G-INTAKE · Work intake", "Confirm type, branch name, scope, context summary · nothing touches git before this")
    d.bus((340, 348), 363, (133, 340, 547), 376)
    for x, t, *s in ((40, "W1 New project", "feature/initial-setup", "from development (created)", "PR → development"),
                     (247, "W2 Feature", "feature/<name>", "from development", "PR → development"),
                     (454, "W3 Bug fix", "bug_fix/<name>", "from development", "PR → development")):
        d.box(x, 378, 186, "p", t, *s, h=88)
    d.arrow((236, 363), (236, 476), (133, 476), (133, 484))
    d.arrow((236, 476), (340, 476), (340, 484))
    d.arrow((443, 363), (443, 476), (547, 476), (547, 484))
    for x, t, *s in ((40, "W4 Hot fix", "hot_fix/<name>", "from main", "PR → main only"),
                     (247, "W5 Infra", "infra/<name>", "Terraform, Docker provider", "PR → development"),
                     (454, "W6 CI/CD", "cicd/<name>", "GitHub Actions", "PR → development")):
        d.box(x, 486, 186, "p", t, *s, h=88)
    d.box(40, 604, 600, "d", "Branch rules", "kebab-case, ≤ 40 chars · tasks <topic>--<task> · sub-agents <topic>--<agent>-<skill>")
    d.note(340, 690, "W5 and W6 also run after any merge when G-DELIVERY says proceed · back-merge of hot fixes stays manual")
    d.legend(714)
    return d


def d3_dag() -> Diagram:
    d = Diagram("Parallel stages with skill sub-agents", "W2 Feature example: one gate per stage; a gate holds only the stages that depend on it.", 920)
    d.box(40, 30, 600, "p", "A11 Intake + A13 Context", "reads the repo and memory · reviewed at G-INTAKE")
    d.arrow((340, 86), (340, 101), (107.5, 101), (107.5, 114))
    row_of_stages(d, 116, (("URS", "delta URS", "G-URS"), ("Requirements", "delta FR, NFR, AC", "G-REQ"),
                           ("Architecture", "impact delta", "G-ARCH"), ("Plan", "task DAG, scopes", "G-PLAN")))
    d.bus((572.5, 200), 214, CX, 228)
    d.stage(40, 230, 135, "UX", "A4 screens", "G-UX")
    d.box(195, 230, 135, "k", "Backend: leave", "3 sub-agents", "models, routes, migr.", h=72)
    d.box(350, 230, 135, "k", "Backend: notify", "2 sub-agents", "models, routes", h=72)
    d.stage(505, 230, 135, "Test authoring", "A9 from AC", "G-TESTS")
    d.arrow((107.5, 314), (107.5, 342))
    d.arrow((262.5, 302), (262.5, 342))
    d.arrow((417.5, 302), (417.5, 342))
    d.stage(40, 344, 135, "UI", "A7 + sub-agents", "G-UI")
    d.box(195, 344, 290, "g", "G-BE · Backend stage", "both modules reviewed together")
    d.arrow((340, 400), (340, 428))
    d.stage(195, 430, 290, "Middleware", "A6 after G-BE", "G-MW")
    d.arrow((107.5, 428), (107.5, 542))
    d.arrow((340, 514), (340, 542))
    d.arrow((572.5, 314), (572.5, 542))
    d.box(40, 544, 600, "d", "A16 Integrator", "Merges every approved task and sub-agent branch into the topic branch")
    d.arrow((340, 600), (340, 615), (107.5, 615), (107.5, 628))
    row_of_stages(d, 630, (("Review", "A8, 3 sub-agents", "G-REVIEW"), ("Test run", "shards in parallel", "G-TESTRUN"),
                           ("Package", "A10 Docker, compose", "G-PACKAGE"), ("Local run", "A17 smoke test", "G-LOCAL")))
    d.arrow((572.5, 714), (572.5, 729), (107.5, 729), (107.5, 742))
    d.stage(40, 744, 135, "Pull request", "→ development", "G-PR")
    d.stage(195, 744, 135, "Delivery", "infra and CI/CD?", "G-DELIVERY")
    d.box(350, 744, 290, "d", "A15 Memory Keeper", "record after every stage and gate", h=84)
    d.arrow((175, 786), (193, 786))
    d.note(340, 872, "Backend and tests start right after G-PLAN · UI waits only for G-UX · middleware only for G-BE")
    d.legend(896)
    return d


def d4_hierarchy() -> Diagram:
    d = Diagram("Parent–child hierarchy", "Orchestrator, work-type agent, stage agents and their skill sub-agents; what flows down and up.", 620)
    d.box(190, 30, 300, "d", "L0 Orchestrator", "Scheduler · Preflight · gates")
    d.arrow((340, 86), (340, 114))
    d.box(190, 116, 300, "p", "L1 W2 Feature agent", "Owns the topic branch, PR and stage gates")
    d.bus((340, 172), 187, (130, 340, 550), 204)
    groups = ((40, "L2 A5 Backend", ("sqlalchemy-models", "fastapi-backend", "db-migrations")),
              (250, "L2 A18 Architect", ("solution-architecture", "api-design", "data-modeling")),
              (460, "L2 A8 Review", ("code-review", "security-review", "traceability-check")))
    for x, title, leaves in groups:
        d.box(x, 206, 180, "p", title, "owns one stage task")
        last = 0
        for i, leaf in enumerate(leaves):
            y = 290 + i * 50
            d.box(x + 20, y, 160, "k", leaf)
            d.arrow((x + 10, y + 20), (x + 18, y + 20))
            last = y + 20
        d.arrow((x + 10, 262), (x + 10, last), head=False)
    d.box(40, 460, 186, "d", "Flows down", "scope, permissions, budget")
    d.box(247, 460, 186, "d", "Flows up", "results, evidence, memory")
    d.box(454, 460, 186, "d", "Stage gates", "owned by level 1")
    d.note(340, 546, "One parent per agent · siblings never talk or share files · a parent answers for its children")
    d.note(340, 568, "L3 sub-agents are leaves: own branch <topic>--<agent>-<skill>, own Langflow job, never pause")
    d.legend(600)
    return d


def d5_task_pattern() -> Diagram:
    d = Diagram("Stage and task pattern", "Every task: budget, agent with skills, contract, checks, retries, commit, memory; every stage ends at its review gate.", 840)
    d.box(190, 30, 300, "d", "Task ready", "dependencies done, gates approved")
    d.arrow((340, 86), (340, 101), (220, 101), (220, 114))
    d.box(40, 116, 360, "d", "Budget reservation", "carved from the run budget")
    d.box(440, 116, 200, "e", "E1 Budget", "raise budget or stop")
    d.arrow((400, 144), (438, 144), dashed=True)
    d.arrow((220, 172), (220, 200))
    d.box(40, 202, 360, "p", "Agent with mapped skills", "own branch and worktree, skill tools only")
    d.box(440, 202, 200, "k", "Skill sub-agents", "optional, level 3")
    d.arrow((400, 215), (438, 215))
    d.arrow((220, 258), (220, 286))
    d.box(40, 288, 360, "d", "Contract gate", "output matches its JSON schema")
    d.box(440, 288, 200, "d", "Retry router", "attempt < max: back to agent")
    d.arrow((400, 305), (438, 305), dashed=True)
    d.arrow((440, 330), (415, 330), (415, 245), (402, 245))
    d.arrow((220, 344), (220, 372))
    d.box(40, 374, 360, "d", "Checks in parallel", "scope, safety, naming, trace, tests")
    d.box(440, 374, 200, "e", "E2 Retries exhausted", "guidance, hand fix, stop")
    d.arrow((400, 390), (425, 390), (425, 335), (438, 335), dashed=True)
    d.arrow((540, 344), (540, 372), dashed=True)
    d.arrow((220, 430), (220, 458))
    d.box(40, 460, 360, "p", "Commit on task branch", "type(module): summary + Run-Id")
    d.box(440, 460, 200, "e", "E3 Security", "send back or stop")
    d.arrow((400, 420), (428, 420), (428, 488), (438, 488), dashed=True)
    d.arrow((220, 516), (220, 544))
    d.box(40, 546, 360, "d", "Memory record", "runs/<run-id>/<task>.md")
    d.arrow((220, 602), (220, 630))
    d.box(40, 632, 360, "g", "Stage review gate", "after all tasks of the stage · approve, changes, reject")
    d.box(440, 632, 200, "d", "Changes requested", "comments go back to agent")
    d.arrow((400, 660), (438, 660), dashed=True)
    d.arrow((220, 688), (220, 716))
    d.box(40, 718, 360, "d", "Dependent stages become ready", "Scheduler starts the next tasks")
    d.note(340, 800, "Dashed arrows are failure or rework paths · sub-agents never stop at a gate")
    d.legend(824)
    return d


def d6_delivery() -> Diagram:
    d = Diagram("Topic-branch delivery", "From integrated code to merged PR: review, tests, package, local environment, security and performance tests, local acceptance, rebase, PR, merge, memory.", 1020)

    def step(y, cls, t, s, gate=None):
        d.box(40, y, 360, cls, t, s)
        if gate:
            d.box(440, y, 200, "g", gate[0], gate[1])
            d.arrow((400, y + 28), (438, y + 28))

    def down(y, from_gate):
        if from_gate:
            d.arrow((540, y + 56), (540, y + 71), (220, y + 71), (220, y + 84))
        else:
            d.arrow((220, y + 56), (220, y + 84))

    seq = ((30, "d", "A16 Integrator", "all approved task branches merged into topic", None),
           (116, "p", "A8 Review", "bandit, semgrep, gitleaks, then 3 sub-agents", ("G-REVIEW", "tech lead")),
           (202, "p", "A9 Test run", "full suite on topic head, shards in parallel", ("G-TESTRUN", "QA lead")),
           (288, "p", "A10 Package", "Dockerfile, compose.yaml, trivy image scan", ("G-PACKAGE", "tech lead")),
           (374, "d", "A17 Local environment", "Docker Compose up, smoke test", None),
           (460, "p", "A20 Security ∥ A21 Performance", "ZAP, authz, threats · k6, baseline", ("G-SECURITY · G-PERF", "tech lead")),
           (546, "d", "Local acceptance", "you try the product with both reports", ("G-LOCAL", "product owner")),
           (632, "p", "Rebase and re-test", "on the latest development", None),
           (718, "p", "Raise PR (agent)", "gh pr create · project CI must be green", ("G-PR", "merge, tech lead")),
           (804, "d", "Clean up + A15 Memory", "branches, worktrees, locks; memory updated", ("G-DELIVERY", "infra and CI/CD?")))
    for i, (y, cls, t, sub, g) in enumerate(seq):
        step(y, cls, t, sub, g)
        if i < len(seq) - 1:
            down(y, g is not None)
    d.box(40, 894, 290, "d", "Any failure or changes", "back to the topic branch for rework")
    d.box(350, 894, 290, "p", "Hot fix", "same steps, PR → main only")
    d.legend(992)
    return d


def d7_infra() -> Diagram:
    d = Diagram("Infra and CI/CD after the merge", "G-DELIVERY decision, W5 Terraform with the Docker provider and W6 GitHub Actions in parallel, reviews, PRs, apply.", 930)
    d.box(40, 30, 600, "d", "Code merged into development", "W5 and W6 read the code, Dockerfile, ports, data stores and memory")
    d.arrow((340, 86), (340, 114))
    d.box(40, 116, 600, "g", "G-DELIVERY · Infra and CI/CD?", "both · infra only · CI/CD only · skip (skip ends the run after a memory update)")
    d.bus((340, 172), 187, (180, 500), 204)
    left = (("p", "W5 Infra agent", "infra/<name>"), ("p", "Terraform", "Docker provider, local state"),
            ("d", "fmt · validate · tflint · checkov", "fix and repeat until clean"), ("d", "terraform plan", "against local Docker"),
            ("g", "G-INFRA · Plan review", "E6 if it destroys or replaces"))
    right = (("p", "W6 CI/CD agent", "cicd/<name>"), ("p", "GitHub Actions", "lint, test, build image, scan"),
             ("d", "actionlint · dry run", "no stored keys"), ("d", "First run on the PR", "evidence for the review"),
             ("g", "G-CICD · Pipeline review", "tech lead"))
    for i in range(5):
        y = 206 + i * 86
        d.box(40, y, 280, *left[i])
        d.box(360, y, 280, *right[i])
        if i < 4:
            d.arrow((180, y + 56), (180, y + 84))
            d.arrow((500, y + 56), (500, y + 84))
    d.arrow((180, 606), (180, 634))
    d.arrow((500, 606), (500, 634))
    d.box(40, 636, 280, "p", "PR infra/<name>", "→ development · G-PR merge")
    d.box(360, 636, 280, "p", "PR cicd/<name>", "→ development · G-PR merge")
    d.join((180, 500), 692, 707, (340, 720))
    d.box(40, 722, 600, "g", "G-APPLY · Apply and first deploy", "terraform apply on local Docker (cloud profile later: through the pipeline)")
    d.arrow((180, 778), (180, 806))
    d.box(40, 808, 280, "d", "Smoke test", "roll back to previous image on failure")
    d.box(360, 808, 280, "d", "Memory updated", "infra.md and pipelines.md")
    d.arrow((320, 836), (358, 836))
    d.legend(904)
    return d


def _design_stage(title, desc, inputs, agent, subs, checks, pack, side, gate, outputs, note, sub_w=None, pack_cls="d"):
    """Shared layout for the URS, Architecture and Planner detail diagrams."""
    d = Diagram(title, desc, 810)
    n = len(inputs)
    w = (600 - 20 * (n - 1)) / n
    xs = [40 + i * (w + 20) for i in range(n)]
    for x, (t, s) in zip(xs, inputs):
        d.box(x, 30, w, "d", t, s)
    d.join([x + w / 2 for x in xs], 86, 101, (340, 114))
    d.box(40, 116, 600, "p", agent[0], agent[1])
    m = len(subs)
    sw = sub_w or (540 - 15 * (m - 1)) / m
    sx = [40 + i * (sw + 15) for i in range(m)]
    d.bus((340, 172), 187, [x + sw / 2 for x in sx], 200)
    for x, (t, s) in zip(sx, subs):
        d.box(x, 202, sw, "k", t, s)
    d.join([x + sw / 2 for x in sx], 258, 273, (220, 286))
    d.box(40, 288, 360, "d", checks[0], checks[1])
    d.box(440, 288, 200, "d", "Retry router", "errors back to the agent")
    d.arrow((400, 316), (438, 316), dashed=True)
    d.arrow((620, 288), (620, 174), dashed=True)
    d.arrow((220, 344), (220, 372))
    d.box(40, 374, 360, pack_cls, pack[0], pack[1])
    d.box(440, 374, 200, "e", side[0], side[1])
    d.arrow((540, 344), (540, 372), dashed=True)
    d.arrow((220, 430), (220, 458))
    d.box(40, 460, 600, "g", gate[0], gate[1], gate[2])
    k = len(outputs)
    ow = (600 - 20 * (k - 1)) / k
    ox = [40 + i * (ow + 20) for i in range(k)]
    d.bus((340, 532), 547, [x + ow / 2 for x in ox], 560)
    for x, (t, s) in zip(ox, outputs):
        d.box(x, 562, ow, "d", t, s)
    for i, line in enumerate(note):
        d.note(340, 652 + 22 * i, line)
    d.legend(652 + 22 * len(note) + 14)
    d.h = 652 + 22 * len(note) + 40
    return d


def d8_urs() -> Diagram:
    return _design_stage(
        "URS stage in detail", "A1 drafts the URS with three skill sub-agents, deterministic checks C01–C12, A2 validates, the product owner signs off at G-URS.",
        (("Need", "from the requester"), ("Context + memory", "existing URS, modules"), ("URS template", "sections, ID scheme")),
        ("A1 URS Author", "drafts urs.json with IDs URS-001, URS-002 …"),
        (("urs-scope", "actors, scope, out of scope"), ("urs-writing", "needs as 'shall' statements"), ("nfr-elicitation", "security, performance, data")),
        ("Checks C01–C12", "template, unique IDs, testable wording"),
        ("A2 URS Validator", "separate prompt, high effort: gaps, conflicts"),
        ("E2 Retries exhausted", "guidance, hand fix, stop"),
        ("G-URS · URS sign-off (product owner)", "verdict pass / needs clarification · every open question answered",
         "approve · request changes (back to A1) · reject"),
        (("urs.json", "contract, run store"), ("urs.md", "docs/agentic/<work>/"), ("Memory record", "runs/<id>/urs.md")),
        ("W2: delta URS (new and changed needs only) · W3/W4: a bug report instead, reviewed at G-BUG",
         "C01–C12 are the URS checks ported from the PoC governance package"),
        pack_cls="p",
    )


def d9_architecture() -> Diagram:
    return _design_stage(
        "Architecture stage in detail", "A18 Architect turns approved requirements into components, data model, API contract, security and deployment views; reviewed at G-ARCH.",
        (("Approved URS", "G-URS"), ("Requirements", "FR, NFR, AC · G-REQ"), ("Current architecture", "docs/architecture, memory")),
        ("A18 Architecture agent", "components, data, APIs, security, deployment"),
        (("solution", "components"), ("data-model", "ERD"), ("api-design", "OpenAPI"), ("security", "threat model"), ("deployment", "Docker topology")),
        ("Architecture checks", "FR/NFR mapped, OpenAPI valid, ERD ok"),
        ("Review pack", "diagrams, ADRs, NFR decisions"),
        ("E2 Retries exhausted", "guidance, hand fix, stop"),
        ("G-ARCH · Architecture review (tech lead)", "components, data model, API contract, security and deployment views",
         "approve · request changes (back to A18) · reject"),
        (("architecture.json", "for A0 and coders"), ("docs/architecture/", "overview, ADRs"), ("openapi.yaml", "API contract"), ("compose topology", "for A10, W5")),
        ("A0 Planner uses the module boundaries for tasks and file scopes · W2: impact delta · W3/W4: skipped",),
        sub_w=96,
    )


def d10_planner() -> Diagram:
    return _design_stage(
        "Planner stage in detail", "A0 turns the approved URS, requirements and architecture into the task DAG with skill sub-agent splits, file scopes and budget; reviewed at G-PLAN.",
        (("URS", "approved"), ("Requirements", "approved"), ("Architecture", "modules, APIs"), ("Templates", "work type, skills")),
        ("A0 Planner", "turns the approved design into a task DAG"),
        (("task-dag-planning", "requirements → tasks"), ("file-scope-allocation", "from module boundaries"), ("cost-estimation", "tokens, time, budget")),
        ("Plan checks", "acyclic, every FR has build + test task"),
        ("Review pack", "DAG picture, scopes, cost, critical path"),
        ("E1 Budget", "if the estimate passes the budget"),
        ("G-PLAN · Plan review (tech lead)", "tasks, parallel stages, sub-agent splits, file scopes, budget",
         "approve · edit then approve · reject"),
        (("run_plan.json", "DAG for the Scheduler"), ("plan.md", "docs/agentic/<work>/"), ("sub-agent splits", "per task, by skill")),
        ("Position: after G-ARCH in W1/W2 · W3/W4 get a short fix plan reviewed inside G-BUG",),
    )


def d11_artifacts() -> Diagram:
    d = Diagram("Where artifacts live", "Human-readable artifacts go into the target repo and are reviewed in the PR; machine artifacts and audit stay in the platform run store.", 520)
    d.panel(40, 30, 290, 300, "Target project repo (in the PR)", (
        "docs/agentic/<work>/urs.md", "  requirements.md, plan.md", "  ux/ screens, wireframes", "  review.md, test-report.md",
        "  local-run.md + screenshots", "docs/architecture/ ADRs,", "  openapi.yaml, erd.md", "src/, tests/, Dockerfile,",
        "  compose.yaml", "infra/, .github/workflows/", ".agentic/memory/"))
    d.panel(350, 30, 290, 300, "Platform run store (git-ignored)", (
        "runs/<run-id>/", "  artifacts/*.json  contracts", "  llm/       raw model answers", "  checks/    every check result",
        "  approvals/ gate requests,", "             decisions", "  ledger.jsonl  tokens, cost", "  trace.jsonl   spans",
        "  preflight_report.json", "  local_run_report.json"))
    d.join((185, 495), 330, 345, (340, 358))
    d.box(40, 360, 600, "g", "Approval Inbox", "Each stage gate shows that stage's artifacts, check results, diff, cost and evidence")
    d.note(340, 452, "<work> = topic branch with / replaced by -, e.g. feature-leave-approval-email")
    d.note(340, 474, "Repo artifacts merge with the code at G-PR · the run store keeps the audit trail and is never committed")
    d.legend(500)
    return d


def d12_integration() -> Diagram:
    d = Diagram("Third-party API integration", "How an external API is captured, designed, approved, built mock-first, tested and recorded.", 800)
    d.box(40, 30, 280, "p", "INT-001 in URS and requirements", "provider, data, auth, volume, cost")
    d.box(360, 30, 280, "d", "Open questions at G-URS", "which provider? test account?")
    d.arrow((320, 58), (358, 58))
    d.arrow((180, 86), (180, 114))
    d.box(40, 116, 600, "k", "A18 skill: integration-design", "adapter port, data mapping, retries, idempotency, webhooks, secret names, fallback")
    d.arrow((340, 172), (340, 200))
    d.box(40, 202, 600, "g", "G-INT · Provider approval", "provider, data shared, expected cost", "you create the account, accept the terms and get test keys")
    d.arrow((340, 274), (340, 302))
    d.box(40, 304, 600, "p", "A19 Integration agent", "own branch <topic>--a19-<provider> · stage gate G-INTB")
    d.bus((340, 360), 375, CX, 388)
    for x, t, s in zip(COLS, ("client-from-spec", "adapter", "webhooks", "contract-tests"),
                       ("official OpenAPI, pinned", "port, retries, breaker", "HMAC verification", "against the mock")):
        d.box(x, 390, 135, "k", t, s)
    d.join(CX, 446, 461, (180, 474))
    d.box(40, 476, 280, "d", "Spec-driven mock", "Docker service in compose.yaml")
    d.box(360, 476, 280, "d", "Checks", "contract, resilience, security tests")
    d.arrow((320, 504), (358, 504))
    d.arrow((500, 532), (500, 547), (340, 547), (340, 560))
    d.box(40, 562, 600, "g", "G-INTB · Integration build", "tests green against the mock, secrets referenced by name only")
    d.bus((340, 618), 633, (180, 500), 646)
    d.box(40, 648, 280, "d", "Local run (G-LOCAL)", "mock by default, sandbox if test keys")
    d.box(360, 648, 280, "d", "Memory: integrations.md", "provider, version, spec source")
    d.note(340, 740, "Agents never create provider accounts, accept terms or handle production keys · tests never call the real provider")
    d.legend(770)
    return d


def d13_secperf() -> Diagram:
    d = Diagram("Security and performance testing", "A20 and A21 run in parallel on their own local Docker Compose instances and end at G-SECURITY and G-PERF before G-LOCAL.", 940)
    d.box(40, 30, 600, "g", "G-PACKAGE approved", "image built and scanned with trivy")
    d.arrow((340, 86), (340, 114))
    d.box(40, 116, 600, "d", "A17 Local environment", "docker compose up: app, database, mocks · smoke test")
    d.bus((340, 172), 187, (180, 500), 204)
    left = (("p", "A20 Security Tester", "own compose instance"), ("k", "Static: SAST + secrets", "bandit, semgrep, gitleaks"),
            ("k", "Supply chain", "pip-audit, licences, trivy"), ("k", "Dynamic: OWASP ZAP", "API scan from openapi.yaml"),
            ("k", "Authz + threat tests", "roles, IDOR, threat-model IDs"), ("g", "G-SECURITY", "critical never waived · high with reason"))
    right = (("p", "A21 Performance Tester", "own compose instance"), ("k", "Targets from NFRs", "p95, throughput, error rate"),
             ("k", "Load test: k6", "smoke, load, stress profiles"), ("k", "Resource profile", "CPU, memory via docker stats"),
             ("k", "Baseline compare", "fail on > 10 % regression"), ("g", "G-PERF", "targets met or accepted with reason"))
    for i in range(6):
        y = 206 + i * 86
        d.box(40, y, 280, *left[i])
        d.box(360, y, 280, *right[i])
        if i < 5:
            d.arrow((180, y + 56), (180, y + 84))
            d.arrow((500, y + 56), (500, y + 84))
    d.join((180, 500), 692, 707, (340, 720))
    d.box(40, 722, 600, "g", "G-LOCAL · Local acceptance", "you try the product with both reports in hand")
    d.bus((340, 778), 793, (133, 340, 547), 806)
    for x, t, sub in ((40, "security-report.md", "+ SARIF for code scanning"), (247, "perf-report.md", "+ k6 JSON summary"),
                      (454, "Memory", "security.md, perf-baseline.json")):
        d.box(x, 808, 186, "d", t, sub)
    d.note(340, 896, "The same checks run in CI (W6): SAST, secret scan, pip-audit, trivy, ZAP baseline, k6 smoke")
    d.legend(920)
    return d


DIAGRAMS = (
    ("01-end-to-end", d1_end_to_end, "The whole run; every stage carries its own review gate (amber label)."),
    ("02-preflight-intake-work-types", d2_intake, "What preflight checks, how intake routes the work, and the branch rules per work type."),
    ("03-parallel-task-dag", d3_dag, "How a feature run fans out into parallel stages and skill sub-agents, one gate per stage."),
    ("08-urs-stage", d8_urs, "The URS stage: drafting, checks, validation, sign-off and outputs."),
    ("09-architecture-stage", d9_architecture, "The new Architecture stage (A18): what it produces and how it is reviewed."),
    ("10-planner-stage", d10_planner, "The Planner (A0): where it sits, what it plans and how the plan is approved."),
    ("11-artifact-map", d11_artifacts, "Where every artifact is stored and where reviewers see it."),
    ("12-third-party-integration", d12_integration, "How a third-party API is designed, approved, built mock-first and tested."),
    ("13-security-performance", d13_secperf, "Security and performance testing in parallel before local acceptance."),
    ("04-parent-child-hierarchy", d4_hierarchy, "Who owns what, and what flows down and up between levels."),
    ("05-task-pattern", d5_task_pattern, "The steps every task goes through, ending at the stage review gate."),
    ("06-topic-branch-delivery", d6_delivery, "From integrated code to a merged pull request."),
    ("07-infra-cicd", d7_infra, "What happens after a merge when you choose to continue with infra and CI/CD."),
)


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    for name, fn, caption in DIAGRAMS:
        diagram = fn()
        svg = diagram.svg()
        (OUT / f"{name}.svg").write_text(svg, encoding="utf-8")
        if name == "01-end-to-end":
            (ROOT / "docs" / "images" / "00-gated-workflow-overview.svg").write_text(svg, encoding="utf-8")
    print("wrote", len(DIAGRAMS), "diagrams")


if __name__ == "__main__":
    main()
