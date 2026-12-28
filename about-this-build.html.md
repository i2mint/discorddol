# About this build

This documentation was built on **2026-12-28 05:44 UTC** from commit 3343ad4 on branch main, for **discorddol 0.0.12** (from pyproject.toml).

#### WARNING
The documentation and the package may be misaligned:

- The documented version (0.0.12) is behind the latest release on PyPI (0.0.13): `pip install discorddol` gives newer code than these docs describe.

## Source

|                     |                                          |
|---------------------|------------------------------------------|
| Commit              | 3343ad4e95b3d8ba2c11f4d388608c604bbdf653 |
| Branch              | main                                     |
| Tags at this commit | none                                     |
| Working tree        | clean                                    |
| Remote              | https://github.com/i2mint/discorddol     |

## Continuous integration

|              |                                                                               |
|--------------|-------------------------------------------------------------------------------|
| Repository   | i2mint/discorddol                                                             |
| Run          | 52233717468                                                                   |
| Ref          | refs/heads/main                                                               |
| Event commit | 3343ad4e95b3d8ba2c11f4d388608c604bbdf653 (in the history of the built commit) |

## Tools

|          |         |
|----------|---------|
| epythet  | 0.2.36  |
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

Latest release: 0.0.13, newer than the documented version (0.0.12).

## Reproduce

```bash
git clone https://github.com/i2mint/discorddol && cd discorddol
git checkout 3343ad4e95b3d8ba2c11f4d388608c604bbdf653
pip install "epythet==0.2.36"
epythet quickstart . --ignore tests/ scrap/ examples/
```

The same data, for machines: build_info.json (schema version 1).
