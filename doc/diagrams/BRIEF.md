# Diagram brief — openBIMAgent diagrams (read this first)

**IMPORTANT — density & size (v2, supersedes earlier guidance):**
The previous 40 diagrams were rejected as TOO SHALLOW: ~6-9 generic nodes, sparse text, no real module paths, no real flow. Do NOT repeat that.
- Use `Detail: faithful` mode (output-spec.md): up to ~24 nodes with zones, real counts, real module paths (`src/openbimagent/assembly/pipeline.py` etc.), real event/protocol names (Scene Graph IR, CompiledUtilityIR, ArtifactManifest, RuleEvidence, JSONL tree, SSE/OpenAPI, approval gates...).
- Canvas: `doc-wide` or larger viewBox (e.g. 1600×900 / 1800×1000), fonts 12-14px node names, 10-11px sublabels. Fill the canvas — no sparse layouts.
- Every node: name (Chinese) + technical sublabel in Geist Mono (path/port/protocol). Every edge: a meaningful label (what is passed, what triggers it).
- Where real data exists (module lists in BRIEF §Project facts, 10 agents, 3 domain packs, 4 milestones, solvers, gates), use ALL of it — do not summarize to 3 boxes.
- Add a summary/annotation line or callout under the diagram stating the key insight, not just decoration.

Skill: `C:/Users/92586/.config/opencode/skills/diagram-design/`
Read `SKILL.md` fully, plus `references/style-guide.md` (tokens) and the specific `references/type-<type>.md` for EACH diagram you draw. Optionally copy structure from `assets/template.html`.

## Skin (default editorial, light)
- paper `#f5f5f5`, paper-2 `#ececec`, ink `#2d3142`, muted `#4f5d75`, soft `#7a8399`
- rule `rgba(45,49,66,0.12)`, accent `#eb6c36` (accent-tint `rgba(235,108,54,0.08)`), link `#2e5aa8`
- Fonts via Google Fonts: Instrument Serif (page title), Geist (node names, sans), Geist Mono (technical sublabels/eyebrows/arrow labels). Chinese text falls back to Noto Sans SC (add `family=Noto+Sans+SC:wght@400;500;600` to the fonts link).

## Hard rules (automatic fail if broken)
1. Rounded right-angle (orthogonal) connectors only, bend radius r=8. NO diagonal lines.
2. Every arrow label has an opaque `#f5f5f5` mask rect behind it AND a visible 6–10px gap above the connector stroke.
3. No overlapping connectors; fan attach points (≥12px apart) when several connectors share a box edge.
4. Arrows drawn BEFORE boxes (z-order).
5. Max complexity per diagram: 9 nodes, 12 arrows, ≤2 accent (coral) elements. Stay within the type's budget in SKILL.md §7.
6. Legend = horizontal strip at the BOTTOM, below a hairline separator; expand viewBox ~60px for it. Never floating inside the diagram.
7. Accessible SVG: `<svg role="img" aria-labelledby="<slug>-title <slug>-desc">`, `<title>` first child (before `<defs>`), IDs prefixed with the file slug. `<title>` ≈ the subject name; `<desc>` = one sentence describing content, not geometry.
8. No shadows, no rounded-2xl (max radius 6–10px), no JetBrains Mono, no dark-cyan glow, no vertical writing-mode text.
9. Page layout: header (eyebrow mono + Instrument Serif h1 + optional subtitle), borderless diagram container (SVG sits directly on paper), footer colophon in Geist Mono.
10. Self-contained single HTML file per diagram; embedded CSS; inline SVG; static (no JS).
11. All node labels in Chinese (project language) where natural; technical sublabels (ports, paths, protocol names) may stay English in Geist Mono.

## Project facts to use as content (openBIMAgent)
Pipeline lifecycle: Playbook → Clarify(slots) → Planner(Scene Graph IR + PLAN/TODO.md) → Schema Gate → Orchestrator(≤4 concurrent subagents) → Vision Loop(SCAD quick-check → Blender render-check) → Domain Gate(rule evidence) → Deliver(IFC/IDS/ArtifactManifest).
Key modules: `src/openbimagent/cli.py` (CLI entry), `assembly/pipeline.py` (run_pipeline), `assembly/batch_executor.py` (approval gates), `assembly/blender_plan.py`/`vectorworks_plan.py` (typed host plans), `assembly/semantic_snapshot.py` (dual-host comparison), `utility/` (CompiledUtilityIR + gravity/network/hydraulic/route solvers), `orchestrator/` (subagent runtime, IPC, control plane, approvals), `deliver/` (IFC/IDS delivery, ArtifactManifest, deliver gate), `vision/` (VLMCritic, SCAD/render loops), `session/` (JSONL event tree, checkpoint/resume), `providers/` (LLM registry: GLM/Gemini/agentrouter/faucet), `server/` (M2 SSE+OpenAPI), `mcp_servers/blender_mcp` & `vectorworks_mcp` (typed MCP hosts), `domain_packs/` (municipal_utility, edo_cyberpunk_district, single_asset_hero), `agents/` (10 subagent roles), `schemas/` (JSON Schema protocol artifacts).
Design constraints: C2 — LLM outputs semantics (Scene Graph IR), solvers output coordinates (CompiledUtilityIR); C5 — Deliver gate accepts only manifest-committed artifacts; artifact-as-protocol (versioned schematized files); session JSONL tree with checkpoint/resume via /tree fork; no LangGraph/CrewAI/AutoGen — minimal kernel ≤8 tools; domain-pack verticality (municipal_utility is mainline). Milestones M0/M1(G1–G7)/M1.5(T1–T7)/M2(SSE+OpenAPI).

## Output
- One file per diagram: `doc/diagrams/<type>.html` (slug = file name without extension).
- Do NOT create an index; do NOT touch other files.
