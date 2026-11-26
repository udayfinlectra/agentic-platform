# Images

Rendered SVG copies of the diagrams, for viewers that do not render Mermaid. The `.mmd` sources in [../diagrams/](../diagrams/) (and the Markdown blueprints) are the source of truth; regenerate with mermaid-cli:

```powershell
npx -p @mermaid-js/mermaid-cli mmdc -i docs/diagrams/10-gated-master-flow.mmd -o docs/images/10-gated-master-flow.svg -b white
```

| Image | Shows |
|---|---|
| [00-gated-workflow-overview.svg](00-gated-workflow-overview.svg) | **v2 overview:** 7 agent stages, each followed by its human gate G1–G7, plus exception gates E1–E3 (hand-drawn, no Mermaid source) |
| [10-gated-master-flow.svg](10-gated-master-flow.svg) | v2 master flow with gates, Resume Run and Dispatcher |
| [11-stage-pattern-v2.svg](11-stage-pattern-v2.svg) | v2 stage pattern with exception gates and a stage gate |
| [12-approval-pause-resume.svg](12-approval-pause-resume.svg) | Pause at a gate, resume after the decision |
| [13-run-states-v2.svg](13-run-states-v2.svg) | v2 run lifecycle |
| [01-system-context.svg](01-system-context.svg) … [09-poc-as-built.svg](09-poc-as-built.svg) | v1 diagrams (see [../diagrams/README.md](../diagrams/README.md)) |
