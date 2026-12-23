# About this build

This documentation was built on **2026-12-23 16:42 UTC** from commit 6c84b3c on branch main, for **discorddol 0.0.10** (from pyproject.toml).

#### WARNING
The documentation and the package may be misaligned:

- The documented version (0.0.10) is behind the latest release on PyPI (0.0.11): `pip install discorddol` gives newer code than these docs describe.

## Source

|                     |                                          |
|---------------------|------------------------------------------|
| Commit              | 6c84b3ce8cca9f4437640ba273450449a0b3cc7a |
| Branch              | main                                     |
| Tags at this commit | none                                     |
| Working tree        | clean                                    |
| Remote              | https://github.com/i2mint/discorddol     |

## Continuous integration

|              |                                                                               |
|--------------|-------------------------------------------------------------------------------|
| Repository   | i2mint/discorddol                                                             |
| Run          | 51384585363                                                                   |
| Ref          | refs/heads/main                                                               |
| Event commit | 6c84b3ce8cca9f4437640ba273450449a0b3cc7a (in the history of the built commit) |

## Tools

|          |         |
|----------|---------|
| epythet  | 0.2.29  |
| Sphinx   | 9.1.1   |
| docutils | 0.22.4  |
| Python   | 3.12.16 |

## Configuration as resolved

|               |                                         |
|---------------|-----------------------------------------|
| theme         | auto (Sphinx theme sphinxawesome_theme) |
| accent        | #6f3f8c                                 |
| api_generator | autosummary                             |
| ignore        | tests/, scrap/, examples/               |
| agent_outputs | true                                    |
| aggregates    | md                                      |
| ai_artifacts  | true                                    |

## Package on PyPI

Latest release: 0.0.11, newer than the documented version (0.0.10).

## Reproduce

```bash
git clone https://github.com/i2mint/discorddol && cd discorddol
git checkout 6c84b3ce8cca9f4437640ba273450449a0b3cc7a
pip install "epythet==0.2.29"
epythet quickstart . --ignore tests/ scrap/ examples/
```

The same data, for machines: build_info.json (schema version 1).
