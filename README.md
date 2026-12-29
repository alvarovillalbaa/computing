# Computing research

**Can each field reproduce the inputs behind a decision?** The inventory keeps ownership explicit after relocation. The archived replay reconstructs only declared inputs in a temporary directory. Historical references retain their original bytes.

[Research questions](docs/research/portable-evidence/README.md) · [References](REFERENCES.md) · [Read the findings](docs/findings.md) · [Results explorer](docs/index.html) · [Versioned sibling manifest](research-workspace.json)

Open the HTML file locally for filtering and comparisons. The catalogue works offline. Linked reports on GitHub point to the reviewed commits.

## How the projects connect

FND-01 defines portable evidence contracts. FND-02 provides decision execution. The low-level and photonic projects retain their legacy status. Cross-field exchanges use pinned artifacts and preserve the original evidence class.

The registry at the local research root maps owners by FIELD/repository. The v1 reader retains the old flat shape for archived fixtures. Inventory checks the registered AI projects individually because that folder also contains Lab projects. The energy archive verifier and legacy stage require locally preserved files. A clean checkout of this coordinator alone runs the fixture suite.

## Reproduce the checks

Place this coordinator and each listed repository in one directory as independent Git checkouts. Use CPython 3.12 from this coordinator. Review the pinned code in a trusted checkout before execution. These commands do not fetch, switch branches, install dependencies or capture new outcomes.

```sh
python3.12 -B field.py inventory
python3.12 -B field.py verify
python3.12 -B field.py replay
python3.12 -B field.py synthesis
python3.12 -E -S -B test_field.py
python3.12 -B catalog.py --verify
```

Append a repository name to `verify` or `replay` for one component. Full replay also runs the field evaluation. `run` is an alias for replay. Inventory is informational. Verification checks the declared files and reports local HEAD separately. Add `--strict` to require the exact Git revision as well. A matching revision does not certify every working file. Preserved local branches can legitimately differ from review branches. For a full release check, use clean sibling checkouts at the manifest revisions.

## Components and integration order

| Owner | Revision | Reviews | Checks |
| --- | --- | --- | --- |
| FND-01 · research-contracts | [ad361f1943](https://github.com/alvarovillalbaa/research-contracts/tree/ad361f19438fa1e3404e1c8b7bc20379a9aaaec9) | [#1](https://github.com/alvarovillalbaa/research-contracts/pull/1) | Artifact checks |
| FND-02 · decision-runtime | [78a432eee6](https://github.com/alvarovillalbaa/decision-runtime/tree/78a432eee6ab4782d75f0321dacc082f88405ceb) | [#2](https://github.com/alvarovillalbaa/decision-runtime/pull/2) | Artifact checks |
| LEGACY-CYBER · photonic-agents | [cf078e654e](https://github.com/alvarovillalbaa/photonic-agents/tree/cf078e654e5eec7c450104a6525b5b5db98de0ea) | [#2](https://github.com/alvarovillalbaa/photonic-agents/pull/2) | Artifact checks |
| LEGACY-LOWLEVEL · low-level-code-exploration | [d2cfa2ea3a](https://github.com/alvarovillalbaa/low-level-code-exploration/tree/d2cfa2ea3aed9ffa7383e98f0c38bf5c79ed1f9a) | Local baseline | Artifact checks |

Review earlier evidence first where a project has two PRs. Check the downstream base after integrating a parent. Update pins only after reviewing the new evidence. Some older experiments rely on locally held sources. Historical publication records list the scope and any exclusions.

## Updating the field

Retain previous protocols, negative outcomes and first refusals. Add a successor in its owning project, rerun the portable checks, and update the reviewed revision, artifact digests and transfer checks together. Record all changed assumptions in the findings. Edit `docs/results.json` and run `python3.12 -B catalog.py` to regenerate the explorer.

## Local workspace commands

Run these commands from the parent research workspace with the original archives present. The event-mission example uses Python 3.11 for replay and 3.12 for audit. Review the manifest and original verifier before invoking it.

```sh
python3.12 -B COMPUTING/computing/scripts/workspace.py inventory --root . --registry research-workspace.json
python3.12 -I -S -B COMPUTING/computing/scripts/verify_archived_study.py EN-04
python3.12 -I -S -B COMPUTING/computing/scripts/verify_archived_study.py EN-05
python3.12 -E -S -B COMPUTING/computing/scripts/legacy_stage.py --receipt-sha256 4fa7815b3aac6fbe94c41f607a4c89674e208ebb8ab8e73682615a403f3d71f0
```

The stage copies only 231 declared files from two registered owners. A hash failure aborts before replay. The shared directory disappears on exit. The original source wrapper runs its own read-only audit. The check reproduced study `26f582ab47ccc646bd9b0e9c39f488bd726cdd2ed003f6e0866e5177486d52a4`.
