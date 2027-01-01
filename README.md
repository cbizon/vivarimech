# mech-vivarium

Prototype: DisMech's CKD-MBD perturbation model (BIOMD0000000613, Peterson-Riggs
calcium homeostasis + FGF23/Klotho/vascular calcification/sclerostin extension)
ported from `dismech-perturb` to a process-bigraph (Vivarium) composite.

The question it tests: can DisMech model *normal physiology* as a composite, express
disease as perturbations of that composite, and read HP phenotypes off the result?
For this one fully wired case, yes.

```bash
uv sync
uv run pytest
```

The repository now also holds the first vertical slice of the model library
described in `docs/mechanistic-model-library.md`, for copper biology. See
[Copper slice](#copper-slice) below and `docs/first-slice-notes.md`.

## What is here

- `src/mech_vivarium/roadrunner_process.py`: one generic `RoadRunnerProcess` that
  advances an SBML or Antimony model with libRoadRunner. The base model and the
  extension are two instances of it, differing only in config and wiring.
- `src/mech_vivarium/steps.py`:
  - `HillSuppressionScale`: the FGF23 → T69 (CYP24A1) feedback from `config.yaml`.
  - `PhenotypeThresholds`: applies the disorder YAML's `ModelVariableDescriptor`
    thresholds and emits HP terms with severity.
- `src/mech_vivarium/document.py`: builds the composite document from the same two
  files `dismech-perturb` reads (`config.yaml` and the disorder YAML).
- `src/mech_vivarium/dismech_sources/`: copies of `model.xml`, `extension.ant`,
  `config.yaml` and `CKD-Mineral_Bone_Disorder.yaml` from
  monarch-initiative/dismech commit `2521dcf` (BSD-3, license included).
- `tests/data/dismech_perturb_BIOMD0000000613.json`: dismech's
  `exports/model_runs` output, used as the reference.

## Document shape

```
healthy/                      perturbed/                    (identical "normal" arms)
  parameters/severity_dial      ...
  parameters/T69_scale
  observables/Plasma_Ca, Plasma_PO4, Plasma_PTH, Plasma_Calcitriol, BMD,
              Osteoclasts, Osteoblasts, FGF23, Soluble_Klotho,
              Vascular_Calcification, Sclerostin, CaPO4_Product
  physiology        Process  (base SBML)  reads GFR, T69_scale; writes P, ECCPhos, PTH, B, Qbone, OC, OB
  extension         Process  (Antimony)   reads ECCPhos_ext, PTH_ext, ...; writes FGF23, sKlotho, ...
  fgf23_suppression Step     FGF23 -> T69_scale
phenotypes
phenotype_readout   Step     healthy/observables + perturbed/observables -> phenotypes
```

Store names are the disorder YAML's variable names. Port names are model ids. The
`base_to_extension` rename (`ECCPhos` → `ECCPhos_ext`) is now just a wire: the base
writes `observables/Plasma_PO4` and the extension's `ECCPhos_ext` port reads it.

A scenario is a list of `(path, value)` overrides on `perturbed/` only, e.g. CASR_LoF
is `perturbed/parameters/severity_dial = 2.0` and
`perturbed/physiology/config/multipliers/T61 = 3.0`.

## Results

- Healthy baseline: no phenotypes.
- All 11 scenarios in `config.yaml` (CASR, CYP27B1, CYP24A1, KL, SLC20A1, SOST, GPD1,
  diets, binders, calcimimetic; all at GFR 2.0 or 1.0) give the same HP terms and
  severities as `dismech-perturb`.
- Observables agree within 0.44% (healthy baseline within 0.15%).
- The gap is scheduling, not the solver. Re-running dismech's loop with this venv's
  libRoadRunner matches the export to ~1e-8. process-bigraph fires the feedback Step
  once at t=0, while dismech skips feedback on the first interval. Turning that
  feedback on at step 0 in dismech's own loop reproduces the offset exactly. The
  other scheduling difference (the extension sees base values from the start of the
  interval, not the end) adds almost nothing.
- Runtime: about 0.4 s per scenario, both arms included.

## Easier than dismech-perturb

- **Coupling is data, not a loop.** `base_to_extension`, the GFR copy, and the
  feedback rule are all wires to named stores. The imperative copy loop is gone, and
  one Process class covers both models.
- **The healthy reference is part of the model.** dismech-perturb runs baseline,
  reference and perturbed simulations from the CLI and compares them in Python. Here
  both arms are siblings in one document, and the phenotype readout is a Step that
  reads both.
- **Perturbation really is "config override on a normal composite".** Scenarios
  never touch code or the healthy arm. A test checks this.
- **Typed and serializable.** Thresholds are registered bigraph-schema types
  (`phenotype_threshold`, `severity_tier`), and the whole thing is a plain dict
  document.
- **Fails fast.** An unknown parameter in a multiplier or `param_overrides` raises.
  dismech-perturb silently skips it.

## Harder

- **Scheduling semantics.** process-bigraph updates are synchronous, and Steps fire at
  t=0. dismech's sequential order (base, then extension, feedback from step 1 on)
  can't be expressed without hacks. Here that costs at most 0.44% and changes no
  phenotype call. A model that is sensitive to operator-splitting order would need
  care, for example a shorter interval.
- **Gene effect vs feedback on the same parameter.** CYP24A1 LoF scales T69, and the
  FGF23 feedback also rewrites T69. In dismech the order of the imperative code
  handles this. Here the Process needed a second input kind (`scale_inputs`, a factor
  on the post-perturbation nominal) so the feedback doesn't overwrite the gene effect.
- **Solver state lives inside the Process.** RoadRunner holds the true state, and the
  stores are `overwrite` views of it. That is fine with one writer per variable. If two
  processes ever wrote the same species, the model would need delta updates and
  re-syncing from the store, which ODE solvers don't do cheaply.
- **The ratio thresholds need a reference arm.** "below" thresholds are ratios to
  healthy, and "above" thresholds are absolute (inherited from dismech). This forces a
  twin arm (2× compute) or a precomputed baseline.
- **Rough edges.** The process-bigraph 1.9 API is thinly documented: registering links,
  `overwrite[...]` types, no `any` type. Learning it took reading the source. Separately,
  libRoadRunner segfaults if you keep `runner.model` after the runner is collected.

## DisMech schema changes that would let it generate this document

`document.py` already generates the composite with no CKD-specific code. But it gets
the structure from the untyped `config.yaml` sidecar, not the schema. To drop the
sidecar:

1. **Model components.** Give `ComputationalModel` a list of components, each with
   role (base/extension), format (SBML/Antimony), file, and integrator settings.
   Today the extension is a separate entry whose `base_model` is free text
   ("Peterson-Riggs 2010 (BIOMD0000000613)"), and it has no file.
2. **Per-component bindings on `ModelVariableDescriptor`.** Make `dataset_identifier`
   a list of `{component, identifier, access: writes|reads}`. For example,
   Plasma_PO4 is `ECCPhos` written by the base and `ECCPhos_ext` read by the
   extension. With that, the shared-store wiring comes straight from the variable
   list, and `base_to_extension` goes away. Coupling-only quantities (GFR, T69 scale)
   would also be variables.
3. **Severity dial as a variable.** Replace `gfr_parameter` / `gfr_ext_parameter` /
   `baseline_gfr` with a variable that has role `parameter` and a healthy value.
4. **Typed couplings.** Make cross-component transfer functions explicit, e.g.
   `{source, target, function: hill, k_half, n, mode: scale}`. Better still, fold them
   into the extension's equations.
5. **Gene effects on `ExperimentalPerturbation`.** It already exists on
   `ComputationalModel` (CASR, hgnc:1514). Add target component, target id, and LoF/GoF
   multipliers, keyed by HGNC CURIE rather than symbol.
6. **Scenarios as schema objects.** Each scenario lists its perturbations, dial value
   and overrides. `causal_root` should be a reference to a pathophysiology node, not a
   name string.
7. **Explicit threshold semantics.** Add `threshold_kind: ratio_of_baseline |
   absolute`. The export already writes this, but the schema only implies it from
   `threshold_direction`. Also name the reference condition.
8. **Simulation settings.** Coupling interval and horizon (`dt_hours`,
   `duration_hours`), aligned with what the SED-ML export already emits.

Items 1–3 are enough to generate the coupled normal-physiology composite. Items 5–7
are enough to generate the perturbations and the readout.

## Model library prototype

A prototype of the library described in `docs/mechanistic-model-library.md`, worked
through for copper biology. Claims are imported or found, run against a normal copper
model, and stored as replayable tests; disagreements are resolved by changing the
model or naming the assumption that explains them; and a worker takes the
highest-value open work from a queue.

```bash
# sources
uv run mech import-dismech src/mech_vivarium/dismech_sources/Wilsons_Disease.yaml \
    --commit a5307fe --select biochemical pathophysiology/1/evidence/3
uv run mech search-biomodels copper
uv run mech import-biomodels BIOMD0000000613 --file src/mech_vivarium/dismech_sources/model.xml

# the loop, by hand
uv run mech test examples/copper/tests/*.yaml
uv run mech replay
uv run mech regress examples/copper/proposals/raise-hepatocyte-release.yaml
uv run mech accept examples/copper/proposals/adopt-saturable-cp-loading.yaml
uv run mech resolve <resolution.yaml>

# what is open
uv run mech conflicts
uv run mech queue
uv run mech state

# browse it: one HTML file with the system drawn as modules, a page per record, the
# lists grouped by module, sources, the trail and the work queue. Superseded versions go in
# a folder beside it. Modules are declared in library/modules.yaml (docs/building.md)
uv run mech site            # writes site/index.html and site/index-history/; open the page in a browser

# the loop, by the worker (needs the `claude` CLI signed in)
uv run mech work --model copper-intestinal-absorption copper-hepatic-systemic --items 5 --max-usd 5
```

- `library/`: the record store. One YAML file per record version at
  `library/<kind>/<id>/vN.yaml`, never rewritten. Kinds: `components`, `assumptions`,
  `models`, `passages`, `claims`, `tests`, `resolutions`, `regressions`, `changes`, `requests`, `work`.
- `library/components/`: normal copper handling as `copper-intestinal-absorption`
  (ATP7A) and `copper-hepatic-systemic` (ATP7B), plus two alternatives to the hepatic
  component that each drop one structural assumption. Wilson's is
  `ATP7B_activity x 0.05` and Menkes is `ATP7A_activity x 0.05` on the perturbed arm.

| Module | What it does |
|---|---|
| `records.py` | The append-only store, and the derived view of an assumption |
| `composite.py` | Twin-arm composite from component records, using `RoadRunnerProcess` |
| `runner.py` | Claim + context to a test record; direction and range comparisons; replay |
| `regression.py` | A proposal (parameter values and component swaps, together) against stored tests |
| `changes.py` | Accept a proposal: new component versions, assumptions moved, stale tests re-run |
| `resolutions.py` | What was decided about a disagreeing test; open conflicts |
| `queue.py` | Ranked open work and the current-state view, both derived |
| `passages.py` | Quoted passages, and the atomic claims drawn from them |
| `dismech_import.py` | DisMech evidence blocks to passages and bridging assumptions |
| `migrate.py` | One-off: whole-quote claims to passages and atomic claims |
| `biomodels_import.py` | A BioModels entry to a component and claims |
| `pubmed.py`, `llm.py` | PubMed E-utilities; one structured question to Claude through the `claude` CLI |
| `worker.py` | Takes the top queue item and does it, leaving a `work` record. It can split a passage, test a claim, resolve a conflict, write an alternative structure, widen the model, and search the literature (abstracts, and open-access full text with tables) |
| `site.py`, `site_template.html` | The library browser: every record version as data in one page, rendered in the browser; conditions and the phenotype terms each shows, from the comparison of `phenotypes.py` |

Tests that call an outside service (BioModels, PubMed, the LLM) are marked `live` and
are not run by default: `uv run pytest -m live`.

`docs/overnight-log.md` is the notebook of the first long unattended run: what the
worker changed, what it refused to change, and where it was stopped.

`docs/first-slice-notes.md` records what the first slice showed and the choices made
where the design docs were ambiguous. `docs/prototype-notes.md` covers what was added
after it.
